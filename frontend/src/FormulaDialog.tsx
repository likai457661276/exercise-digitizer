import { useEffect, useMemo, useRef, useState } from 'react'
import { Alert, Input, Modal, Segmented, Spin } from 'antd'
import katex from 'katex'

export const katexOptions = { trust: false, throwOnError: true, maxExpand: 1000, maxSize: 50 } as const

const iframeSrc = import.meta.env.BASE_URL + 'resource/kityformula/index.html'
type Mode = 'visual' | 'source'
type Status = 'loading' | 'ready' | 'limited' | 'failed'

function renderFormula(latex: string, block: boolean, output: 'mathml' | 'htmlAndMathml' = 'htmlAndMathml') {
  try {
    return katex.renderToString(latex, { ...katexOptions, output, displayMode: block })
  } catch {
    return ''
  }
}

function hasSameMeaning(original: string, serialized: string, block: boolean) {
  function mathml(value: string) {
    return renderFormula(value, block, 'mathml').replace(/<annotation\b[^>]*>[\s\S]*?<\/annotation>/g, '')
  }
  const first = mathml(original)
  return first !== '' && first === mathml(serialized)
}

export function FormulaDialog({ initialLatex, block, editing, onSave, onCancel }: {
  initialLatex: string
  block: boolean
  editing: boolean
  onSave: (latex: string) => boolean
  onCancel: () => void
}) {
  const frame = useRef<HTMLIFrameElement>(null)
  const [latex, setLatex] = useState(initialLatex)
  const [mode, setMode] = useState<Mode>('visual')
  const [status, setStatus] = useState<Status>('loading')
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const intent = useRef<'save' | 'source'>()
  const preview = useMemo(() => latex ? renderFormula(latex, block) : '', [latex, block])

  function confirm(value: string) {
    const source = value.trim()
    if (!source || /\\placeholder\b/.test(source)) {
      setError('请填完公式模板中的空格。')
    } else if (!renderFormula(source, block)) {
      setError('公式暂时无法渲染，请检查符号和括号。')
    } else if (!onSave(value === initialLatex ? value : source)) {
      setError('找不到原来的公式位置，请关闭后重新打开。')
    }
  }

  useEffect(() => {
    if (mode !== 'visual') return
    function onMessage(event: MessageEvent) {
      if (event.source !== frame.current?.contentWindow || event.origin !== 'null') return
      const { type, value } = event.data ?? {}
      if (type === 'kityformula:ready' && typeof value === 'string') {
        setStatus(!latex || hasSameMeaning(latex, value, block) ? 'ready' : 'limited')
      } else if (type === 'kityformula:unsupported') {
        setStatus('limited')
      } else if (type === 'kityformula:error') {
        intent.current = undefined
        setPending(false)
        setStatus('failed')
      } else if (type === 'kityformula:source' && typeof value === 'string' && intent.current) {
        const action = intent.current
        intent.current = undefined
        setPending(false)
        if (action === 'source') {
          setLatex(value)
          setMode('source')
        } else {
          confirm(value)
        }
      }
    }
    window.addEventListener('message', onMessage)
    return () => window.removeEventListener('message', onMessage)
  }, [mode, latex, block, onSave])

  useEffect(() => {
    if (mode !== 'visual' || status !== 'loading') return
    const timeout = window.setTimeout(() => setStatus('failed'), 10000)
    return () => window.clearTimeout(timeout)
  }, [mode, status])

  useEffect(() => {
    if (!pending) return
    const timeout = window.setTimeout(() => {
      intent.current = undefined
      setPending(false)
      setError('暂时无法读取公式，请重试。')
    }, 4000)
    return () => window.clearTimeout(timeout)
  }, [pending])

  function read(action: 'save' | 'source') {
    if (!frame.current?.contentWindow || intent.current) return
    intent.current = action
    setError('')
    setPending(true)
    frame.current.contentWindow.postMessage({ type: 'kityformula:read' }, '*')
  }

  function changeMode(next: Mode) {
    if (next === mode || pending) return
    setError('')
    if (next === 'source' && status === 'ready') {
      read('source')
    } else {
      if (next === 'visual') setStatus('loading')
      setMode(next)
    }
  }

  return <Modal open width={760} rootClassName="formula-dialog"
    title={`${editing ? '编辑' : '插入'}${block ? '块公式' : '行内公式'}`}
    onCancel={onCancel} onOk={() => mode === 'visual' ? read('save') : confirm(latex)} okText="保存公式"
    okButtonProps={{ disabled: pending || (mode === 'visual' ? status !== 'ready' : !latex.trim()) }}>
    <div className="formula-dialog-mode">
      <Segmented options={[{ label: '可视化编辑', value: 'visual' }, { label: '源码', value: 'source' }]}
        value={mode} onChange={changeMode} disabled={pending} aria-label="公式编辑方式" />
    </div>
    {mode === 'visual' ? <>
      {status === 'loading' && <Spin size="small" aria-label="正在加载公式编辑器" />}
      {status === 'limited' && <Alert showIcon type="info" message="此公式可查看预览，切换到源码可以完整编辑。" />}
      {status === 'failed' && <Alert showIcon type="error" message="可视化编辑器暂不可用，可切换到源码继续编辑。" />}
      {(status === 'ready' || status === 'loading') && <iframe title="KityFormula 可视化公式编辑器"
        ref={frame} className="formula-iframe" sandbox="allow-scripts" src={iframeSrc}
        style={{ visibility: status === 'ready' ? 'visible' : 'hidden' }}
        onLoad={() => frame.current?.contentWindow?.postMessage({ type: 'kityformula:init', value: latex }, '*')} />}
      {status === 'ready' && <p className="formula-dialog-hint">从工具栏选择符号或模板，点击虚线框填写。</p>}
    </> : <Input.TextArea aria-label="LaTeX 源码" spellCheck={false} autoCapitalize="off" autoComplete="off"
      value={latex} rows={4} onChange={event => { setLatex(event.target.value); setError('') }} />}
    {preview && (mode === 'source' || status === 'limited' || status === 'failed') &&
      <div className="formula-dialog-preview" dangerouslySetInnerHTML={{ __html: preview }} />}
    {error && <p className="formula-dialog-feedback" role="status">{error}</p>}
  </Modal>
}
