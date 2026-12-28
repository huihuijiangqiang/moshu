import { describe, expect, it } from 'vitest'
import { Editor } from '@tiptap/core'
import StarterKit from '@tiptap/starter-kit'
import { AiDraft } from './AiDraft'
import { ParagraphIdentity, ensureParagraphIds } from './ParagraphIdentity'
import { Provenance } from './Provenance'
import { canonicalBody } from '@/editor/use-novel-editor'

/** NodeView 依赖 Vue 渲染，单测里用不带 NodeView 的扩展验证命令与事务行为 */
const Plain = AiDraft.extend({ addNodeView: undefined })

function makeEditor() {
  return new Editor({
    element: document.createElement('div'),
    extensions: [StarterKit, Plain, Provenance],
    content: '<p>原有正文。</p>'
  })
}

/** 草稿容器内部的段落文本。只看容器内，不受容器之后的正文影响。 */
function draftParagraphTexts(editor: Editor): string[] {
  const texts: string[] = []
  editor.state.doc.descendants((node) => {
    if (node.type.name !== 'aiDraft') return
    node.descendants((child) => {
      if (child.type.name === 'paragraph') texts.push(child.textContent)
    })
  })
  return texts
}

describe('AiDraft', () => {
  it('空章初始化、候选的流式更新与舍弃不发送正文更新，采纳才发送一次', () => {
    const editor = new Editor({
      element: document.createElement('div'), extensions: [StarterKit, Plain, Provenance, ParagraphIdentity],
      content: ''
    })
    const bodies: string[] = []
    editor.on('update', () => bodies.push(canonicalBody(editor).html))
    ensureParagraphIds(editor)
    editor.commands.insertAiDraft()
    editor.commands.appendDraftText('还未决定的段落。')
    editor.commands.setDraftCandidateId('first')
    editor.commands.setDraftStatus('pending')
    editor.commands.rejectDraftById('first')
    editor.commands.insertPersistedDraft({ id: 'second', runId: 'r1', content: '重新审阅。' })
    expect(bodies).toHaveLength(0)
    editor.commands.acceptDraftById('second', '确定的正文。')
    expect(bodies).toHaveLength(1)
    expect(bodies[0]).toContain('确定的正文。')
    editor.destroy()
  })

  it('续写结束用服务端拼接结果更新指定候选，不触发正文保存', () => {
    const editor = makeEditor()
    const changes: string[] = []
    editor.on('update', () => changes.push(canonicalBody(editor).html))
    editor.commands.insertPersistedDraft({ id: 'first', runId: null, content: '另一个候选' })
    editor.chain().focus('end').insertAiDraft().setDraftCandidateId('resumed').run()
    expect(editor.commands.setDraftContentById('resumed', '左手')).toBe(true)
    editor.commands.appendDraftText('左手打开门。')
    expect(editor.commands.setDraftContentById('resumed', '左手打开门。\n天亮了。')).toBe(true)
    expect(editor.commands.setDraftContentById('unknown', '不能写入')).toBe(false)
    expect(draftParagraphTexts(editor)).toEqual(['另一个候选', '左手打开门。', '天亮了。'])
    expect(changes).toHaveLength(0)
    editor.destroy()
  })

  it('插入草稿容器并流式追加文本', () => {
    const editor = makeEditor()
    editor.commands.insertAiDraft()
    editor.commands.appendDraftText('风雪')
    editor.commands.appendDraftText('停了')
    expect(editor.getHTML()).toContain('data-ai-draft')
    expect(editor.getText()).toContain('风雪停了')
    editor.destroy()
  })

  it("'\n' 追加时开新段落", () => {
    const editor = makeEditor()
    editor.commands.insertAiDraft()
    editor.commands.appendDraftText('第一段')
    editor.commands.appendDraftText('\n')
    editor.commands.appendDraftText('第二段')
    // 数节点而不是数 HTML 里的 <p>：字符串切片会一直切到文档末尾，
    // 把草稿容器之后的正文段落也算进来。
    expect(draftParagraphTexts(editor)).toEqual(['第一段', '第二段'])
    editor.destroy()
  })

  it('采纳后草稿解包为正文，容器消失', () => {
    const editor = makeEditor()
    editor.commands.insertAiDraft()
    editor.commands.appendDraftText('被采纳的句子')
    let pos = -1
    editor.state.doc.descendants((node, p) => {
      if (node.type.name === 'aiDraft') pos = p
    })
    expect(pos).toBeGreaterThan(-1)
    editor.commands.acceptDraftAt(pos)
    expect(editor.getHTML()).not.toContain('data-ai-draft')
    expect(editor.getText()).toContain('被采纳的句子')
    editor.destroy()
  })

  it('采纳真实生成草稿时保留 run 和原文指纹', () => {
    const editor = makeEditor()
    editor.commands.insertAiDraft()
    editor.commands.appendDraftText('第一段\n第二段')
    editor.commands.setDraftRunId('run-1')
    let pos = -1
    editor.state.doc.descendants((node, p) => {
      if (node.type.name === 'aiDraft') pos = p
    })
    editor.commands.acceptDraftAt(pos)

    const html = editor.getHTML()
    expect(html).toContain('data-ai-run-id="run-1"')
    expect(html.match(/data-ai-source-hash=/g)).toHaveLength(2)
    expect(draftParagraphTexts(editor)).toEqual([])
    editor.destroy()
  })

  it('流式写入不进 history —— 撤销一次即回到插入前', () => {
    const editor = makeEditor()
    const before = editor.getHTML()
    editor.commands.insertAiDraft()
    for (const ch of '很多很多增量字符') editor.commands.appendDraftText(ch)
    editor.commands.undo()
    expect(editor.getHTML()).toBe(before)
    editor.destroy()
  })

  it('rejectAllDrafts 跳过已锁定的草稿', () => {
    const editor = makeEditor()
    editor.commands.insertAiDraft()
    editor.commands.appendDraftText('锁定内容')
    editor.commands.setDraftStatus('locked')
    editor.commands.rejectAllDrafts()
    expect(editor.getHTML()).toContain('data-ai-draft')
    editor.destroy()
  })

  it('恢复持久候选时保留候选标识且不会重复插入', () => {
    const editor = makeEditor()
    expect(editor.commands.insertPersistedDraft({ id: 'draft-1', runId: 'run-1', content: '甲\n乙' })).toBe(true)
    expect(editor.commands.insertPersistedDraft({ id: 'draft-1', runId: 'run-1', content: '重复' })).toBe(false)
    expect(draftParagraphTexts(editor)).toEqual(['甲', '乙'])
    expect(editor.getHTML()).toContain('draft-1')
    editor.destroy()
  })

  it('自动保存序列化会排除未采纳候选，采纳后才进入正文', () => {
    const editor = makeEditor()
    editor.commands.insertPersistedDraft({ id: 'draft-1', runId: 'run-1', content: '候选内容' })

    expect(canonicalBody(editor).html).toBe('<p>原有正文。</p>')
    expect(canonicalBody(editor).characters).toBe(5)
    expect(canonicalBody(editor).words).toBe(4)

    editor.commands.acceptDraftById('draft-1')
    expect(canonicalBody(editor).html).toContain('候选内容')
    expect(canonicalBody(editor).html).toContain('data-ai-run-id="run-1"')
    editor.destroy()
  })

  it('采纳时用服务端筛选后的正文替换旧候选，拒绝段落不会回流', () => {
    const editor = makeEditor()
    editor.commands.insertPersistedDraft({ id: 'draft-reviewed', runId: 'run-reviewed', content: '保留段落\n已拒绝段落' })

    // The side-panel review can finish after the streamed full candidate has
    // already been mounted in the editor. The accept response contains only
    // the paragraphs the author kept; passing it to the command must replace
    // the node in one transaction instead of unwrapping the stale candidate.
    expect(editor.commands.acceptDraftById('draft-reviewed', '保留段落')).toBe(true)
    const body = canonicalBody(editor).html
    expect(body).toContain('保留段落')
    expect(body).not.toContain('已拒绝段落')
    expect(body).toContain('data-ai-run-id="run-reviewed"')
    editor.destroy()
  })

  it('采纳作为单次事务，可一次撤销回到采纳前正文', () => {
    const editor = makeEditor()
    const before = canonicalBody(editor).html
    editor.commands.insertPersistedDraft({ id: 'draft-undo', runId: 'run-undo', content: '待审第一段\n待审第二段' })
    editor.commands.acceptDraftById('draft-undo')
    expect(canonicalBody(editor).html).toContain('待审第一段')

    editor.commands.undo()
    expect(canonicalBody(editor).html).toBe(before)
    editor.destroy()
  })

  it('可以按候选标识只舍弃指定草稿', () => {
    const editor = makeEditor()
    editor.commands.insertPersistedDraft({ id: 'draft-1', runId: 'run-1', content: '第一份' })
    editor.commands.insertPersistedDraft({ id: 'draft-2', runId: 'run-2', content: '第二份' })
    expect(editor.commands.rejectDraftById('draft-1')).toBe(true)
    expect(editor.getText()).not.toContain('第一份')
    expect(editor.getText()).toContain('第二份')
    editor.destroy()
  })
})
