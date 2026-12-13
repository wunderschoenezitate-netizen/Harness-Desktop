// @vitest-environment jsdom
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { join } from 'node:path';
import { tmpdir } from 'node:os';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import React from 'react';
import { beforeAll, afterAll, afterEach, expect, it, vi } from 'vitest';
import { createChannelsStore } from '@/process/projects/channelsStore';
import { ProjectRightPanelView } from '@/renderer/components/projects/ProjectRightPanel';
import en from '@/renderer/services/i18n/locales/en-US/conversation.json';

const dispatch = vi.hoisted(() => vi.fn());
vi.mock('@/common/platform/bridge', () => ({
  bridge: { buildProvider: (name: string) => ({ invoke: (value: unknown) => dispatch(name, value) }) },
}));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => en.channels[key.split('.')[2] as keyof typeof en.channels] ?? key }),
}));
vi.mock('@/common', () => ({ ipcBridge: {} }));
vi.mock('@/renderer/pages/conversation/Preview', () => ({}));
vi.mock('@/renderer/pages/conversation/explorer/ExplorerContainer', () => ({}));
const root = mkdtempSync(join(tmpdir(), 'channels-'));
const store = createChannelsStore(
  root,
  () => join(root, 'missing.py'),
  () => root
);
const address = { projectId: 'demo', channel: 'notes' };
afterEach(cleanup);
beforeAll(() => {
  // Arco's responsive/observer hooks need these in jsdom.
  window.matchMedia ??= ((query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: () => {},
    removeListener: () => {},
    addEventListener: () => {},
    removeEventListener: () => {},
    dispatchEvent: () => false,
  })) as typeof window.matchMedia;
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  } as unknown as typeof ResizeObserver;
});
afterAll(() => rmSync(root, { recursive: true, force: true }));
it('replaces the raw note on disk without losing repeated lines or blank lines', async () => {
  const pending = store.post({ ...address, text: '42%\n\n42%\n  due Fri' });
  const raw = store.list(address)[0];
  await pending;
  expect(store.list(address)).toEqual([
    expect.objectContaining({ id: expect.not.stringMatching(raw.id), text: '- 42%\n\n- 42%\n-   due Fri' }),
  ]);
  expect(() => store.list({ ...address, projectId: '../escape' })).toThrow();
});
it('switches feeds, sends a post to the project thread and approves a proposal once', async () => {
  const seo = { ...address, channel: 'seo' };
  const proposal = await store.post({ ...seo, text: 'Record sources', ruleProposal: true });
  dispatch.mockImplementation(async (name: string, value: unknown) => {
    if (name === 'projects:list') return [{ id: 'demo' }];
    if (name === 'projects:threads:start') return { ok: true };
    return store[name.split(':')[2] as keyof typeof store](value);
  });
  const { startProjectThread } = await import('@/renderer/components/projects/ProjectRightPanel');
  render(
    React.createElement(ProjectRightPanelView, {
      projectId: 'demo',
      tab: 'channels',
      threads: [],
      artifacts: [],
      contextFiles: [],
      notes: '',
      onTabChange: vi.fn(),
      onNotesChange: vi.fn(),
      onOpenThread: vi.fn(),
      onOpenFile: vi.fn(),
      onOpenSkills: vi.fn(),
      onStartThread: (title) => startProjectThread({ projectId: 'demo', title }),
    })
  );
  expect(screen.getByText('Notes').closest('button')?.getAttribute('aria-pressed')).toBe('true');
  fireEvent.click(screen.getByText('SEO Stats'));
  await screen.findByText('Record sources');
  fireEvent.click(screen.getByText('Send to Thread'));
  await waitFor(() =>
    expect(dispatch).toHaveBeenCalledWith('projects:threads:start', { projectId: 'demo', title: 'Record sources' })
  );
  await waitFor(() => expect(screen.getByText('Approve Rule Proposal').closest('button')?.disabled).toBe(false));
  fireEvent.click(screen.getByText('Approve Rule Proposal'));
  await waitFor(() => expect(screen.queryByText('Approve Rule Proposal')).toBeNull());
  store.approve({ ...seo, id: proposal?.id });
  expect(readFileSync(join(root, 'RULES.md'), 'utf8')).toBe('\nRecord sources\n');
});
