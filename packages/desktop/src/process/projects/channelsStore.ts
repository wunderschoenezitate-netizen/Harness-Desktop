import { execFile } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import {
  appendFileSync,
  openSync,
  closeSync,
  constants,
  existsSync,
  mkdirSync,
  readFileSync,
  renameSync,
  writeFileSync,
} from 'node:fs';
import { join } from 'node:path';
import { z } from 'zod';

const address = z.object({
  projectId: z.string().regex(/^[\w-]+$/),
  channel: z.enum(['notes', 'workmap', 'seo', 'reddit', 'cards']),
});
const content = z
  .string()
  .max(100000)
  .refine((value) => Boolean(value.trim()));
const post = z.object({
  text: content,
  image: z
    .string()
    .regex(/^data:image\/png;base64,[A-Za-z0-9+/=]+$/)
    .optional(),
  ruleProposal: z.boolean().optional(),
});
const entry = post.extend({
  text: z.string(),
  id: z.string(),
  createdAt: z.number(),
  approved: z.boolean().optional(),
});
type Entry = z.infer<typeof entry>;

export async function formatNote(raw: string, script: string) {
  const lines = content.parse(raw).split(/\r?\n/);
  const fallback = lines
    .map((line) => (line.trim() && !/^\s*([-*+] |\d+\. |#)/.test(line) ? '- ' + line : line))
    .join('\n');
  if (!existsSync(script)) return fallback;
  return new Promise<string>((resolve) => {
    const child = execFile('python3', [script], { timeout: 5000 }, (error, out) => {
      const formatted = out.replace(/\r?\n$/, '').split(/\r?\n/);
      const valid =
        !error &&
        formatted.length === lines.length &&
        formatted.every((line, i) => line === lines[i] || line.replace(/^(?:[-*+] |#{1,6} )/, '') === lines[i]);
      resolve(valid ? formatted.join('\n') : fallback);
    });
    child.stdin?.on('error', () => resolve(fallback));
    child.stdin?.end(raw);
  });
}

/** Resolve every request against the configured project before accessing disk. */
export function createChannelsStore(root: string, script: () => string, repoFor: (id: string) => string | undefined) {
  function feed(value: unknown) {
    const { projectId, channel } = address.parse(value);
    const repo = repoFor(projectId);
    if (!repo) throw new Error('Unknown project');
    const dir = join(root, projectId, 'channels');
    const file = join(dir, channel + '.jsonl');
    const list = (): Entry[] =>
      existsSync(file)
        ? readFileSync(file, 'utf8')
            .split('\n')
            .filter(Boolean)
            .map((line) => entry.parse(JSON.parse(line)))
        : [];
    function save(entries: Entry[]) {
      mkdirSync(dir, { recursive: true });
      const tmp = file + '.tmp-' + randomUUID();
      writeFileSync(tmp, entries.map((item) => JSON.stringify(item) + '\n').join(''), { flag: 'wx', mode: 0o600 });
      renameSync(tmp, file);
    }
    return { list, save, repo, channel };
  }
  const target = address.extend({ id: z.string() });
  return {
    list: (value: unknown) => feed(value).list(),
    async post(value: unknown) {
      const data = post.parse(value);
      const { list, save, channel } = feed(value);
      const raw = { ...data, id: randomUUID(), createdAt: Date.now() };
      save([...list(), raw]);
      if (channel !== 'notes') return raw;
      const text = await formatNote(raw.text, script());
      const entries = list();
      const current = entries.find((item) => item.id === raw.id);
      if (!current) return;
      const formatted = { ...current, text, id: randomUUID(), createdAt: Date.now() };
      save([...entries.filter((item) => item.id !== raw.id), formatted]);
      return formatted;
    },
    delete(value: unknown) {
      const { id } = target.parse(value);
      const { list, save } = feed(value);
      save(list().filter((item) => item.id !== id));
      return { ok: true };
    },
    formatNote: (value: unknown) => formatNote(post.parse(value).text, script()),
    approve(value: unknown) {
      const { id } = target.parse(value);
      const { list, save, repo } = feed(value);
      const entries = list();
      const item = entries.find((row) => row.id === id);
      if (!item?.ruleProposal) throw new Error('Missing proposal');
      if (!item.approved) {
        const fd = openSync(
          join(repo, 'RULES.md'),
          constants.O_APPEND | constants.O_CREAT | constants.O_WRONLY | constants.O_NOFOLLOW
        );
        try {
          appendFileSync(fd, '\n' + item.text + '\n');
        } finally {
          closeSync(fd);
        }
        item.approved = true;
        save(entries);
      }
      return item;
    },
  };
}
