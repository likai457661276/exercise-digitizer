import { useEffect, useRef, useState, type MutableRefObject } from 'react'
import { Button, Space } from 'antd'
import { EditorContent, Extension, useEditor, useEditorState, type Editor } from '@tiptap/react'
import { closeHistory } from '@tiptap/pm/history'
import { DOMSerializer, Fragment } from '@tiptap/pm/model'
import { NodeSelection } from '@tiptap/pm/state'
import StarterKit from '@tiptap/starter-kit'
import Image from '@tiptap/extension-image'
import { Mathematics } from '@tiptap/extension-mathematics'
import { TableKit } from '@tiptap/extension-table'
import katex from 'katex'

import { FormulaDialog, katexOptions } from './FormulaDialog'
import { FigureGroup } from './FigureGroup'

export function escapeHtml(value: string) {
  return value.replace(/[&<>"']/g, char => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[char] ?? char))
}

export function splitAtSelection(editor: Editor | null): [string, string] | null {
  if (!editor) return null
  const { doc, selection, schema } = editor.state
  const serializer = DOMSerializer.fromSchema(schema)
  function fragment(from: number, to: number) {
    const container = document.createElement('div')
    container.append(serializer.serializeFragment(doc.cut(from, to).content))
    return container.textContent?.trim() || container.querySelector('img, [data-latex]') ? container.innerHTML : ''
  }
  const left = fragment(0, selection.from)
  const right = fragment(selection.from, doc.content.size)
  return left && right ? [left, right] : null
}

type MovedAnswer = { number: number; html: string }
export type AnswerMove = { answer: MovedAnswer; added: boolean }
const FILL_BLANK = '____'

const AnswerMoveHistory = Extension.create({
  name: 'answerMoveHistory',
  addGlobalAttributes() {
    // The document attribute lets the stem's undo/redo carry the answer with it.
    return [{ types: ['doc'], attributes: { movedAnswer: { default: null, rendered: false } } }]
  },
})

export function fillBlankFromSelection(editor: Editor | null, answerHtml?: string | null): boolean {
  if (!editor) return false
  const { doc, selection, schema, tr } = editor.state
  const { $from, $to, from, to } = selection
  if (selection.empty || !$from.sameParent($to) || !$from.parent.isTextblock) return false

  const fragment = $from.parent.content.cut($from.parentOffset, $to.parentOffset)
  const selected = fragment.textBetween(0, fragment.size, '', node => node.type.name === 'inlineMath' ? node.attrs.latex : '')
  if (!selected.trim() || selected.includes(FILL_BLANK)) return false

  let number = (doc.attrs.movedAnswer as MovedAnswer | null)?.number ?? 0
  for (const match of `${doc.textContent}\n${answerHtml ?? ''}`.matchAll(/〔(\d{1,6})〕/g)) {
    number = Math.max(number, Number(match[1]))
  }
  number += 1
  const label = `〔${number}〕`
  const paragraph = document.createElement('p')
  paragraph.append(`${label} `, DOMSerializer.fromSchema(schema).serializeFragment(fragment))

  const answer: MovedAnswer = { number, html: paragraph.outerHTML }
  editor.view.dispatch(closeHistory(tr.replaceWith(from, to, schema.text(FILL_BLANK))
    .setDocAttribute('movedAnswer', answer)))
  editor.view.dispatch(closeHistory(editor.state.tr))
  editor.commands.focus()
  return true
}

export function ExerciseHtml({ html }: { html: string }) {
  const root = useRef<HTMLDivElement>(null)
  useEffect(() => {
    for (const node of root.current?.querySelectorAll<HTMLElement>('[data-latex]') ?? []) {
      const source = node.dataset.latex ?? ''
      try {
        katex.render(source, node, { ...katexOptions, displayMode: node.dataset.type === 'block-math' })
      } catch {
        node.textContent = source
        node.classList.add('formula-error')
        node.title = '公式渲染失败'
      }
    }
  }, [html])
  return <div ref={root} className="exercise-html" dangerouslySetInnerHTML={{ __html: html }} />
}

type FormulaInput = { block: boolean; latex: string; position: number; editing: boolean }

function selectedFigure(editor: Editor | null) {
  const selection = editor?.state.selection
  return selection instanceof NodeSelection && ['image', 'figureGroup'].includes(selection.node.type.name)
    ? selection.node : null
}

export type FigureMove = { figure: string; remaining: string }

function moveFigure(editor: Editor): FigureMove | null {
  const node = selectedFigure(editor)
  if (!node) return null
  const serializer = DOMSerializer.fromSchema(editor.schema)
  const html = (content: Fragment) => {
    const container = document.createElement('div')
    container.append(serializer.serializeFragment(content))
    return container.innerHTML
  }
  return { figure: html(Fragment.from(node)), remaining: html(editor.state.tr.deleteSelection().doc.content) }
}

export function RichEditor({ value, onChange, label, handle, onFillBlank, onLocateFigure, onMoveFigure }: {
  value: string
  onChange: (html: string, move?: AnswerMove) => void
  label: string
  handle?: MutableRefObject<Editor | null>
  onFillBlank?: () => void
  onLocateFigure?: (blockIds: string[]) => void
  onMoveFigure?: (move: FigureMove) => void
}) {
  const [formula, setFormula] = useState<FormulaInput>()
  const callback = useRef(onChange)
  callback.current = onChange
  const editor = useEditor({
    extensions: [
      StarterKit,
      ...(onFillBlank ? [AnswerMoveHistory] : []),
      Image.configure({ allowBase64: false }),
      FigureGroup,
      TableKit.configure({ table: { resizable: false } }),
      Mathematics.configure({
        katexOptions,
        inlineOptions: { onClick: (node, position) => setFormula({ block: false, latex: node.attrs.latex, position, editing: true }) },
        blockOptions: { onClick: (node, position) => setFormula({ block: true, latex: node.attrs.latex, position, editing: true }) },
      }),
    ],
    content: value,
    editorProps: { attributes: { 'aria-label': label, role: 'textbox', 'aria-multiline': 'true' } },
    onUpdate: ({ editor: active, transaction }) => {
      const previous = transaction.before.attrs.movedAnswer as MovedAnswer | null | undefined
      const current = active.state.doc.attrs.movedAnswer as MovedAnswer | null | undefined
      const html = active.getHTML()
      if ((current?.number ?? 0) > (previous?.number ?? 0) && current) {
        callback.current(html, { answer: current, added: true })
      } else if ((previous?.number ?? 0) > (current?.number ?? 0) && previous) {
        callback.current(html, { answer: previous, added: false })
      } else callback.current(html)
    },
  })
  const figureState = useEditorState({
    editor,
    selector: ({ editor: active }) => {
      const node = selectedFigure(active)
      const ids: string[] = []
      if (node?.type.name === 'figureGroup') ids.push(...node.attrs.panels.map((panel: { sourceBlock: string }) => panel.sourceBlock).filter(Boolean))
      else active?.state.doc.descendants(child => {
        if (child.type.name === 'figureGroup' && !ids.length) {
          ids.push(...child.attrs.panels.map((panel: { sourceBlock: string }) => panel.sourceBlock).filter(Boolean))
        }
      })
      return { selected: !!node, ids }
    },
  })
  useEffect(() => {
    if (handle) handle.current = editor
    return () => { if (handle) handle.current = null }
  }, [editor, handle])
  useEffect(() => {
    if (editor && editor.getHTML() !== value) {
      editor.chain().setMeta('addToHistory', false).setContent(value, { emitUpdate: false }).run()
    }
  }, [value, editor])

  function insertFormula(block: boolean) {
    if (editor) setFormula({ block, latex: '', position: editor.state.selection.from, editing: false })
  }

  function saveFormula(latex: string) {
    if (!formula || !editor) return false
    const { block, editing, position } = formula
    if (editing && latex === formula.latex) {
      setFormula(undefined)
      return true
    }
    const chain = editor.chain().focus()
    const saved = editing
      ? (block ? chain.updateBlockMath({ latex, pos: position }) : chain.updateInlineMath({ latex, pos: position })).run()
      : (block ? chain.insertBlockMath({ latex, pos: position }) : chain.insertInlineMath({ latex, pos: position })).run()
    if (saved) setFormula(undefined)
    return saved
  }

  return <div className="rich-editor">
    <Space size={2} wrap className="editor-toolbar">
      <Button size="small" type="text" aria-label="粗体" onMouseDown={event => event.preventDefault()}
        onClick={() => editor?.chain().focus().toggleBold().run()}><strong>B</strong></Button>
      <Button size="small" type="text" aria-label="斜体" onMouseDown={event => event.preventDefault()}
        onClick={() => editor?.chain().focus().toggleItalic().run()}><em>I</em></Button>
      <Button size="small" type="text" onMouseDown={event => event.preventDefault()}
        onClick={() => editor?.chain().focus().toggleOrderedList().run()}>编号</Button>
      <Button size="small" type="text" onMouseDown={event => event.preventDefault()}
        onClick={() => insertFormula(false)}>行内公式</Button>
      <Button size="small" type="text" onMouseDown={event => event.preventDefault()}
        onClick={() => insertFormula(true)}>块公式</Button>
      <Button size="small" type="text" onMouseDown={event => event.preventDefault()}
        onClick={() => editor?.chain().focus().insertTable({ rows: 2, cols: 3, withHeaderRow: true }).run()}>表格</Button>
      <Button size="small" type="text" onMouseDown={event => event.preventDefault()}
        onClick={() => editor?.chain().focus().addRowAfter().run()}>加行</Button>
      {onFillBlank && <Button size="small" type="text" onMouseDown={event => event.preventDefault()}
        onClick={onFillBlank}>变填空</Button>}
      {onLocateFigure && !!figureState?.ids.length && <Button size="small" type="text"
        onMouseDown={event => event.preventDefault()} onClick={() => onLocateFigure(figureState.ids)}>定位原图</Button>}
      {onMoveFigure && <Button size="small" type="text" disabled={!figureState?.selected}
        onMouseDown={event => event.preventDefault()} onClick={() => {
          const move = editor && moveFigure(editor)
          if (move) onMoveFigure(move)
        }}>移图到解析</Button>}
    </Space>
    <EditorContent editor={editor} />
    {formula && <FormulaDialog initialLatex={formula.latex} block={formula.block} editing={formula.editing}
      onCancel={() => setFormula(undefined)} onSave={saveFormula} />}
  </div>
}
