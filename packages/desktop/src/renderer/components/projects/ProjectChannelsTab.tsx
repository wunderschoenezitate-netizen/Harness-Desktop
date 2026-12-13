import React, { useState } from 'react';
import { Button, Input, Message } from '@arco-design/web-react';
import { useTranslation } from 'react-i18next';
import useSWR from 'swr';
import { bridge } from '@/common/platform/bridge';

const channels = ['notes', 'workmap', 'seo', 'reddit', 'cards'] as const;
type Channel = (typeof channels)[number];
type Address = { projectId: string; channel: Channel };
type Post = { id: string; text: string; createdAt: number; image?: string; ruleProposal?: boolean; approved?: boolean };
const list = bridge.buildProvider<Post[], Address>('projects:channels:list');
const post = bridge.buildProvider<Post, Address & { text: string }>('projects:channels:post');
const approve = bridge.buildProvider<Post, Address & { id: string }>('projects:channels:approve');

async function copy(item: Post) {
  if (!item.image) return navigator.clipboard.writeText(item.text);
  const image = await (await fetch(item.image)).blob();
  await navigator.clipboard.write([
    new ClipboardItem({ 'text/plain': new Blob([item.text], { type: 'text/plain' }), 'image/png': image }),
  ]);
}

type Props = {
  projectId: string;
  resolveId: () => Promise<string | undefined>;
  onStartThread: (title: string) => Promise<unknown>;
};
export function ProjectChannelsTab({ projectId, resolveId, onStartThread }: Props) {
  const { t } = useTranslation();
  const [channel, setChannel] = useState<Channel>('notes');
  const [drafts, setDrafts] = useState<Partial<Record<Channel, string>>>({});
  const [busy, setBusy] = useState(false);
  const draft = drafts[channel] ?? '';
  const { data, error, mutate } = useSWR(
    ['project-channels', projectId, channel],
    async () => {
      const id = await resolveId();
      if (!id) throw new Error('Missing project');
      const address = { projectId: id, channel };
      const items = await list.invoke(address);
      if (!Array.isArray(items)) throw new Error('Invalid feed');
      return { address, items };
    },
    { refreshInterval: 10000 }
  );
  async function run(action: () => Promise<unknown>) {
    setBusy(true);
    try {
      await action();
    } catch {
      Message.error(t('common.error'));
    } finally {
      setBusy(false);
    }
  }
  async function publish(id?: string) {
    if (!data) return;
    const result = id
      ? await approve.invoke({ ...data.address, id })
      : await post.invoke({ ...data.address, text: draft });
    if (!result?.id) throw new Error('Channel update failed');
    if (!id) setDrafts((prev) => ({ ...prev, [channel]: '' }));
    await mutate();
  }
  return (
    <div role='tabpanel' data-tab='channels' className='flex flex-col min-h-0 flex-1 p-12px gap-12px overflow-y-auto'>
      <div className='flex flex-wrap gap-6px'>
        {channels.map((key) => (
          <Button
            key={key}
            size='mini'
            shape='round'
            type={key === channel ? 'primary' : 'secondary'}
            aria-pressed={key === channel}
            style={{ maxWidth: '100%', whiteSpace: 'normal', height: 'auto', paddingBlock: 4 }}
            onClick={() => setChannel(key)}
          >
            {t(`conversation.channels.${key}`)}
          </Button>
        ))}
      </div>
      <div className='flex-1 overflow-y-auto min-h-80px'>
        {error && <div role='alert'>{t('common.error')}</div>}
        {data?.items.toReversed().map((item) => (
          <article key={item.id} className='bg-2 rounded-12px p-12px mb-8px text-t-primary text-left'>
            <time className='text-12px text-t-secondary'>{new Date(item.createdAt).toLocaleString()}</time>
            <div className='whitespace-pre-wrap my-8px' style={{ overflowWrap: 'anywhere' }}>
              {item.text}
            </div>
            {item.image && <img className='max-w-full' alt='' src={item.image} />}
            <div className='flex flex-wrap gap-6px'>
              {[
                { key: 'thread', action: () => onStartThread(item.text) },
                { key: 'copy', action: () => copy(item) },
                ...(item.ruleProposal && !item.approved ? [{ key: 'approve', action: () => publish(item.id) }] : []),
              ].map(({ key, action }) => (
                <Button
                  key={key}
                  disabled={busy}
                  size='mini'
                  style={{ maxWidth: '100%', whiteSpace: 'normal', height: 'auto', paddingBlock: 4 }}
                  onClick={() => void run(action)}
                >
                  {t(`conversation.channels.${key}`)}
                </Button>
              ))}
            </div>
          </article>
        ))}
      </div>
      <Input.TextArea
        aria-label={t(`conversation.channels.${channel}`)}
        disabled={busy}
        autoSize={{ minRows: 2, maxRows: 6 }}
        value={draft}
        onChange={(value) => setDrafts((prev) => ({ ...prev, [channel]: value }))}
      />
      <Button
        className='self-end'
        size='small'
        type='primary'
        disabled={!data || busy || !draft.trim()}
        onClick={() => void run(() => publish())}
      >
        {t('common.send')}
      </Button>
    </div>
  );
}
