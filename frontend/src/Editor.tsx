import { useEffect, useRef, useState, type MutableRefObject } from 'react'
import { Button, Space } from 'antd'
import { EditorContent, useEditor, type Editor } from '@tiptap/react'
import { DOMSerializer } from '@tiptap/pm/model'
import StarterKit from '@tiptap/starter-kit'
import Image from '@tiptap/extension-image'
import { Mathematics } from '@tiptap/extension-mathematics'
import { TableKit } from '@tiptap/extension-table'
import katex from 'katex'

import { FormulaDialog, katexOptions } from './FormulaDialog'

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

export function RichEditor({ value, onChange, label, handle }: {
  value: string
  onChange: (html: string) => void
  label: string
  handle?: MutableRefObject<Editor | null>
}) {
  const [formula, setFormula] = useState<FormulaInput>()
  const callback = useRef(onChange)
  callback.current = onChange
  const editor = useEditor({
    extensions: [
      StarterKit,
      Image.configure({ allowBase64: false }),
      TableKit.configure({ table: { resizable: false } }),
      Mathematics.configure({
        katexOptions,
        inlineOptions: { onClick: (node, position) => setFormula({ block: false, latex: node.attrs.latex, position, editing: true }) },
        blockOptions: { onClick: (node, position) => setFormula({ block: true, latex: node.attrs.latex, position, editing: true }) },
      }),
    ],
    content: value,
    editorProps: { attributes: { 'aria-label': label, role: 'textbox', 'aria-multiline': 'true' } },
    onUpdate: ({ editor: active }) => callback.current(active.getHTML()),
  })
  useEffect(() => {
    if (handle) handle.current = editor
    return () => { if (handle) handle.current = null }
  }, [editor, handle])
  useEffect(() => {
    if (editor && editor.getHTML() !== value) editor.commands.setContent(value, { emitUpdate: false })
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
    </Space>
    <EditorContent editor={editor} />
    {formula && <FormulaDialog initialLatex={formula.latex} block={formula.block} editing={formula.editing}
      onCancel={() => setFormula(undefined)} onSave={saveFormula} />}
  </div>
}
