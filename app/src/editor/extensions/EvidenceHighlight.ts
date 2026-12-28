import { Extension, type Editor } from '@tiptap/core'
import { Plugin, PluginKey } from '@tiptap/pm/state'
import { Decoration, DecorationSet } from '@tiptap/pm/view'

const evidence = new PluginKey<DecorationSet>('evidenceHighlight')

/** A view-only mark survives editor redraws without entering the saved document or undo history. */
export const EvidenceHighlight = Extension.create({
  name: 'evidenceHighlight',
  addProseMirrorPlugins() {
    return [new Plugin({
      key: evidence,
      state: {
        init: () => DecorationSet.empty,
        apply(tr, existing) {
          const position = tr.getMeta(evidence)
          if (position === undefined) return tr.docChanged ? DecorationSet.empty : existing
          if (position === null) return DecorationSet.empty
          const node = tr.doc.nodeAt(position)
          if (!node?.isBlock) return DecorationSet.empty
          return DecorationSet.create(tr.doc, [
            Decoration.node(position, position + node.nodeSize, { class: 'review-located-paragraph' })
          ])
        }
      },
      props: { decorations: state => evidence.getState(state) }
    })]
  }
})

export function highlightEditorEvidence(editor: Editor, block: HTMLElement | null) {
  if (editor.isDestroyed) return
  let position: number | null = null
  if (block) {
    if (!editor.view.dom.contains(block)) return
    const resolved = editor.state.doc.resolve(editor.view.posAtDOM(block, 0))
    if (resolved.depth < 1) return
    position = resolved.before()
  }
  editor.view.dispatch(editor.state.tr.setMeta(evidence, position)
    .setMeta('preventUpdate', true).setMeta('addToHistory', false))
}
