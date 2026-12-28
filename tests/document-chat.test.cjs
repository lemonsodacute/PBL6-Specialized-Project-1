// Run from the repository root with node --test tests/document-chat.test.cjs.
const assert = require('node:assert/strict');
const { test } = require('node:test');
const { readFileSync } = require('node:fs');
const ts = require('typescript');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const read = path => readFileSync(path, 'utf8');

function compile(code, imports = {}, bindings = {}) {
  const result = ts.transpileModule(code, { fileName: 'component.tsx', compilerOptions: {
    module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX,
  } });
  const exports = {};
  new Function('exports', 'require', ...Object.keys(bindings), result.outputText)(
    exports, key => imports[key] ?? (key === 'react/jsx-runtime' ? require(key) : {}), ...Object.values(bindings));
  return exports;
}

const quality = compile(read('lib/question-quality.ts'));
const docs = compile(read('lib/question-documents.ts'), { './question-quality': quality });
const page = read('app/dashboard/question-banks/[bankId]/documents/page.tsx');
const selection = page.slice(page.indexOf('  function chooseDefaults'), page.indexOf('  function draftEditDisabled'));
for (const flag of ['UNSUPPORTED', 'AMBIGUOUS', 'REVIEW_UNAVAILABLE', 'POTENTIAL_DUPLICATE', 'EDITED_AFTER_CHECK']) {
  test(`Bulk selection cannot bypass ${flag}`, () => {
    const draft = { id: 'x', type: 'mcq_single', content: 'Cổng mặc định của HTTPS?', options: ['443','80'],
      answers: ['443'], explanation: '', default_points: 1, quality_check: { status: 'review', flags: [flag], grounded: false } };
    let chosen;
    const approvals = {};
    const actions = compile(selection + '\nexport {chooseAll,chooseDefaults}', {}, {
      drafts: [draft], quality: {}, existing: new Set(), bank: { questions: [] }, document: { images: [] },
      setSelected: ids => { chosen = ids; }, normalize: docs.normalizeDraftContent, ...docs, approvals,
    });
    actions.chooseDefaults({ questions: [draft] });
    assert.deepEqual(chosen, []);
    actions.chooseAll();
    assert.deepEqual(chosen, []);
    assert.equal(docs.documentImportReview([draft], ['x'], []).readyCount, 0);
    approvals.x = JSON.stringify(draft);
    actions.chooseAll();
    assert.deepEqual(chosen, flag === 'POTENTIAL_DUPLICATE' ? [] : ['x']);
    draft.answers = ['80'];
    assert.equal(docs.documentImportReview([draft], ['x'], [], [], [], approvals).readyCount, 0);
  });
}

const chat = read('components/chat/SupportAssistant.tsx');
const handlers = chat.slice(chat.indexOf('  const report ='), chat.indexOf('  const start =')) +
  chat.slice(chat.indexOf('  const act ='), chat.indexOf('  const showHistory =')) + '\nexport {act}';
class ApiError extends Error {
  constructor(code) { super(code); this.code = code; }
}
for (const code of ['STREAM_INCOMPLETE', 'AI_TIMEOUT', 'STREAM_ABORTED', 'OFFLINE']) {
  test(`Preserve unanswered question and partial answer on ${code}`, async () => {
    const question = 'Giải thích chương 2';
    const session = { id: '1', messages: [] };
    const state = {};
    const retry = { current: null };
    const { act } = compile(handlers, {}, {
      session, draft: question, retry, lock: { current: false }, streamAbort: {}, mounted: { current: true },
      epoch: { current: 0 }, ApiError, pathname: '/student', jumpDown() {}, setBlocked() {}, aiErrorMessage() {},
      setDraft: s => state.draft = s, setInterrupted: s => state.partial = s, setStreamingText() {},
      setPendingUserText() {}, setBusy: x => state.busy = x, setError: msg => state.error = msg,
      supportAssistant: { get: async () => ({ data: session }), actStream: async (_, __, options) => {
        if (code !== 'AI_TIMEOUT') options.onDelta('Chưa đầy đủ');
        throw code === 'OFFLINE' ? new TypeError() : new ApiError(code);
      } },
    });
    await act('message');
    assert.equal(state.draft, question);
    assert.equal(state.partial, code === 'AI_TIMEOUT' ? '' : 'Chưa đầy đủ');
    assert.equal(state.busy, false);
    assert.ok(state.error);
    assert.ok(retry.current.client_id);
  });
}

test('Render the exact PDF page and escape untrusted quotes', () => {
  const { Citation } = compile(read('components/chat/StudyChat.tsx') + '\nexport {Citation}', {
    './StudyChat.module.css': { default: {} },
  });
  const claim = { answer: 'Ví dụ', page: 7, quote: '<b>source</b>', context: 'Before <b>source</b> after', chunk_id: 'chunk-15' };
  const render = c => renderToStaticMarkup(React.createElement(Citation, { claim: c, url: 'blob:local' }));
  const pdf = render(claim);
  assert.match(pdf, /href="blob:local#page=7"/);
  assert.match(pdf, /<mark>&lt;b&gt;source&lt;\/b&gt;<\/mark>/);
  const word = render({ ...claim, page: null, section: 'Hệ điều hành' });
  assert.match(word, /Hệ điều hành · Đoạn 15/);
  assert.doesNotMatch(word, /#page=/);
});

test('Range validation rejects invalid PDF bounds', () => {
  const { invalidRange } = compile(read('components/DocumentRange.tsx'));
  assert.equal(invalidRange({page_count: 4}, {page_from: null, page_to: null}), false);
  assert.equal(invalidRange({page_count: 4}, {page_from: 2, page_to: 4}), false);
  for (const range of [{page_from:0}, {page_to:5}, {page_from:3,page_to:2}, {page_from:1.5}])
    assert.equal(invalidRange({page_count:4}, range), true);
});
