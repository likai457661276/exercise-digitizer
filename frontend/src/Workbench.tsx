import { useCallback, useEffect, useRef, useState } from 'react'
import { Alert, App, Button, Collapse, Empty, Input, Select, Space, Spin, Tag } from 'antd'
import { ArrowLeftOutlined, CheckOutlined, PlusOutlined } from '@ant-design/icons'
import type { Editor } from '@tiptap/react'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import {
  api, categories, contentUrl, dataOf, errorLabels, messageOf, statuses, useLoad,
  type Draft, type Exercise, type ReviewNote, type Schema,
} from './api'
import { RichEditor, escapeHtml, fillBlankFromSelection, splitAtSelection, type AnswerMove, type FigureMove } from './Editor'
import { Heading, RunState } from './Materials'
import { Preview } from './Preview'

const empty: Draft = { question_no: '', content_html: '<p></p>', tag_ids: [], answer_html: null, analysis_html: null }
const fields = { content_html: '题干', answer_html: '答案', analysis_html: '解析' } as const
type Field = keyof typeof fields

function editable(item?: Exercise): Draft {
  if (!item) return { ...empty }
  return {
    question_no: item.question_no ?? '', content_html: item.content_html,
    answer_html: item.answer_html, analysis_html: item.analysis_html, tag_ids: item.tag_ids,
  }
}

function useActiveTime() {
  const lastActivity = useRef(Date.now())
  const elapsed = useRef(0)
  useEffect(() => {
    const timer = window.setInterval(() => {
      if (!document.hidden && document.hasFocus() && Date.now() - lastActivity.current < 30000) elapsed.current += 1
    }, 1000)
    return () => window.clearInterval(timer)
  }, [])
  return { elapsed, touch: () => { lastActivity.current = Date.now() } }
}

export function Workbench() {
  const { id = '' } = useParams()
  const [search] = useSearchParams()
  const { message, modal } = App.useApp()
  const load = useCallback(async () => {
    const [run, labels] = await Promise.all([
      api.GET('/api/v1/parse-runs/{identifier}/exercises', { params: { path: { identifier: id } } }),
      api.GET('/api/v1/tags'),
    ])
    return { run: dataOf(run), tags: dataOf(labels) }
  }, [id])
  const { value, error, reload } = useLoad(load)
  const [selected, setSelected] = useState<string | null>(search.get('exercise'))
  const [draft, setDraft] = useState<Draft>(empty)
  const [draftKey, setDraftKey] = useState('')
  const [page, setPage] = useState(1)
  const [busy, setBusy] = useState(false)
  const [field, setField] = useState<Field>('content_html')
  const [figureFocus, setFigureFocus] = useState<{ box: number[] }>()
  const [uploadingFigure, setUploadingFigure] = useState(false)
  const [note, setNote] = useState('')
  const [issues, setIssues] = useState<NonNullable<ReviewNote['error_types']>>([])
  const [disposition, setDisposition] = useState<Record<string, string>>({})
  const editor = useRef<Editor | null>(null)
  const answerEditor = useRef<Editor | null>(null)
  const analysisEditor = useRef<Editor | null>(null)
  const uploadInput = useRef<HTMLInputElement>(null)
  const reviewScroll = useRef<HTMLDivElement>(null)
  const draftContext = useRef({ key: draftKey, field })
  draftContext.current = { key: draftKey, field }
  const time = useActiveTime()
  const run = value?.run
  const questions = run?.exercises ?? []
  const item = selected === 'new' ? undefined : questions.find(question => question.id === selected) ?? questions[0]
  const itemKey = item ? `${item.id}/${item.revision}` : (selected === 'new' ? 'new' : '')
  const itemsOpen = run && !run.ground_truth_snapshot_id
  const changes = itemKey === draftKey && JSON.stringify(draft) !== JSON.stringify(editable(item))

  useEffect(() => {
    if (itemKey === draftKey) return
    setDraft(editable(item))
    setDraftKey(itemKey)
    setPage(current => item?.source.pages[0] ?? current)
    setNote('')
    setIssues([])
  }, [item, itemKey, draftKey])

  useEffect(() => {
    setField('content_html')
    setFigureFocus(undefined)
    reviewScroll.current?.scrollTo({ top: 0 })
  }, [item?.id, selected === 'new'])

  function select(which: string) {
    if (which === item?.id || which === selected) return
    if (changes) {
      modal.confirm({ title: '切换题目？', content: '当前编辑尚未保存。', okText: '切换', cancelText: '继续编辑',
        onOk: () => { setSelected(which); time.elapsed.current = 0 } })
    } else {
      setSelected(which)
      time.elapsed.current = 0
    }
  }

  function notes(): ReviewNote {
    return { note, error_types: issues, duration_seconds: Math.min(3600, time.elapsed.current) }
  }

  async function action(callback: () => Promise<void>, success: string) {
    setBusy(true)
    try {
      await callback()
      time.elapsed.current = 0
      setNote('')
      setIssues([])
      reload()
      void message.success(success)
    } catch (err) {
      void message.error(messageOf(err))
      reload()
    } finally {
      setBusy(false)
    }
  }

  async function save() {
    if (item) {
      return dataOf(await api.PATCH('/api/v1/exercises/{identifier}/draft', {
        params: { path: { identifier: item.id } }, body: { ...draft, ...notes(), revision: item.revision },
      }))
    }
    return dataOf(await api.POST('/api/v1/parse-runs/{identifier}/exercises', {
      params: { path: { identifier: id } }, body: { ...draft, ...notes(), pages: [page] },
    }))
  }

  function approve() {
    void action(async () => {
      const previouslySaved = !changes && !!item
      const ready = previouslySaved ? item : await save()
      setSelected(ready.id)
      dataOf(await api.POST('/api/v1/exercises/{identifier}/approve', {
        params: { path: { identifier: ready.id } }, body: {
          ...(previouslySaved ? notes() : { note: '', duration_seconds: 0 }), revision: ready.revision,
        },
      }))
    }, '已确认入库')
  }

  function updateStem(content_html: string, move?: AnswerMove) {
    setDraft(old => {
      if (!move) return { ...old, content_html }
      const { answer, added } = move
      let answerHtml = old.answer_html === '<p></p>' ? '' : old.answer_html ?? ''
      if (!added) answerHtml = answerHtml.replace(answer.html, '')
      else if (!answerHtml.includes(`〔${answer.number}〕`)) answerHtml += answer.html
      return { ...old, content_html, answer_html: answerHtml || null }
    })
    if (move?.added) void message.success('已将所选内容移入答案')
  }

  function fillBlank() {
    if (busy || draftKey !== itemKey) return
    if (!fillBlankFromSelection(editor.current, draft.answer_html)) {
      void message.warning('请在题干的同一段或单元格内选中要挖空的内容。')
    }
  }

  function split() {
    if (!item) return
    const parts = splitAtSelection(editor.current)
    if (!parts) {
      void message.warning('请先把光标放在题干的拆分位置。')
      return
    }
    void action(async () => {
      const result = dataOf(await api.POST('/api/v1/exercises/{identifier}/split', {
        params: { path: { identifier: item.id } },
        body: { ...notes(), revision: item.revision, parts: [
          { ...draft, content_html: parts[0] },
          { ...empty, content_html: parts[1], tag_ids: draft.tag_ids },
        ] },
      }))
      setSelected(result[0].id)
    }, '已拆为两题')
  }

  const next = item ? questions[questions.findIndex(q => q.id === item.id) + 1] : undefined
  function merge() {
    if (!item || next?.status !== 'draft') return
    const join = (a?: string | null, b?: string | null) => a || b ? `${a ?? ''}${b ?? ''}` : null
    void action(async () => {
      const result = dataOf(await api.POST('/api/v1/exercises/merge', { body: {
        ...notes(), first_id: item.id, first_revision: item.revision, second_id: next.id, second_revision: next.revision,
        result: {
          ...draft, content_html: draft.content_html + next.content_html,
          answer_html: join(draft.answer_html, next.answer_html), analysis_html: join(draft.analysis_html, next.analysis_html),
          tag_ids: [...new Set([...(draft.tag_ids ?? []), ...next.tag_ids])],
        },
      } }))
      setSelected(result.id)
    }, '已合并题目')
  }

  function locateBox(box: number[]) {
    setPage(box[0])
    setFigureFocus({ box })
  }

  function locateFigures(blockIds: string[]) {
    const boxes = blockIds.flatMap(id => item?.source.boxes?.[id] ? [item.source.boxes[id]] : [])
    if (!boxes.length) return
    const number = boxes[0][0]
    const panels = boxes.filter(box => box[0] === number)
    locateBox([number, Math.min(...panels.map(box => box[1])), Math.min(...panels.map(box => box[2])),
      Math.max(...panels.map(box => box[3])), Math.max(...panels.map(box => box[4]))])
  }

  function insertAsset(assetId: string, alt?: string) {
    const handle = { content_html: editor, answer_html: answerEditor, analysis_html: analysisEditor }[field]
    return handle.current?.chain().focus().setImage({ src: contentUrl(assetId), alt: alt ?? '配图' }).run()
  }

  async function uploadFigure(file: File) {
    const context = draftContext.current
    setUploadingFigure(true)
    try {
      const asset = dataOf(await api.POST('/api/v1/parse-runs/{identifier}/figure-assets', {
        params: { path: { identifier: id } }, body: { file: file.name },
        bodySerializer: () => {
          const body = new FormData()
          body.append('file', file)
          return body
        },
      }))
      if (draftContext.current.key === context.key && draftContext.current.field === context.field) {
        insertAsset(asset.id, asset.name)
      }
      reload()
      void message.success('配图已添加到本材料')
    } catch (err) {
      void message.error(messageOf(err))
    } finally {
      setUploadingFigure(false)
    }
  }

  function moveToAnalysis(from: 'content_html' | 'answer_html', { figure, remaining }: FigureMove) {
    setDraft(old => ({
      ...old, [from]: from === 'answer_html' && remaining === '<p></p>' ? null : remaining,
      analysis_html: (old.analysis_html === '<p></p>' ? '' : old.analysis_html ?? '') + figure,
    }))
    setField('analysis_html')
  }

  function insertBlock(block: Schema['BlockOut']) {
    setPage(block.page)
    if (block.box) locateBox([block.page, ...block.box])
    if (block.asset_id && item) {
      if (insertAsset(block.asset_id, block.caption || undefined)) setDisposition(old => ({ ...old, [block.id]: item.id }))
    }
    else if (item && block.text && block.kind !== 'empty_page') {
      editor.current?.commands.insertContent(`<p>${escapeHtml(block.text)}</p>`)
      setField('content_html')
      setDisposition(old => ({ ...old, [block.id]: item.id }))
    }
  }

  const selectTags = Object.entries(categories).map(([category, label]) => ({
    label, options: (value?.tags ?? []).filter(tag => tag.category === category && (tag.active || draft.tag_ids?.includes(tag.id)))
      .map(tag => ({ label: tag.active ? tag.name : `${tag.name}（已停用）`, value: tag.id })),
  }))
  const relatedAssets = (run?.figure_assets ??
    [...new Map(questions.flatMap(question => question.assets)
      .map(asset => [asset.id, { id: asset.id, name: asset.original_name, solution_only: false }])).values()])
    .filter(asset => field !== 'content_html' || !asset.solution_only)

  if (error && !run) return <section className="page"><Alert showIcon type="error" message={error} /></section>
  if (!run) return <section className="page"><Spin /></section>
  return (
    <section className="page workbench" onPointerDown={time.touch} onKeyDown={time.touch}>
      <Link to="/materials" className="back-link"><ArrowLeftOutlined /> 材料与解析</Link>
      <Heading title="习题校验" caption={run.source.original_name}
        extra={<Space>
          {run.ground_truth_snapshot_id
            ? <><Tag color="green">材料已审核</Tag><Link to="/quality">查看评估</Link></>
            : <><RunState run={run.run} /><Button icon={<CheckOutlined />} loading={busy}
              disabled={run.run.status !== 'succeeded'} onClick={() => action(async () => {
                dataOf(await api.POST('/api/v1/parse-runs/{identifier}/complete-review', {
                  params: { path: { identifier: id } }, body: { disposition, ...notes() },
                }))
              }, '材料审核已完成')}>完成整份审核</Button></>}
        </Space>} />
      {error && <Alert showIcon type="error" message={error} />}
      {!!run.warnings.length && <Alert showIcon type="warning" message={run.warnings.join(' · ')} />}
      <div className="review-grid">
        <Preview material={run.preview ?? run.source} page={page} boxes={item?.source.boxes ?? {}}
          focus={figureFocus} onPage={number => { setFigureFocus(undefined); setPage(number) }} />
        <section className="review-panel" aria-label="候选习题">
          <div className="panel-bar">
            <h2>候选习题 <small>{questions.length}</small></h2>
            {itemsOpen && <Button size="small" icon={<PlusOutlined />} onClick={() => select('new')}>补录习题</Button>}
          </div>
          {!!(questions.length || selected === 'new') && <div className="question-choices" aria-label="选择题目">
              {questions.map((question, index) =>
                <Button key={question.id} size="small" aria-pressed={item?.id === question.id}
                  type={item?.id === question.id ? 'primary' : 'default'} onClick={() => select(question.id)}>
                  {question.question_no || index + 1}{question.status === 'approved' && question.review_status !== 'draft' ? ' ✓' : ''}
                </Button>)}
              {selected === 'new' && <Tag color="processing">补录中</Tag>}
          </div>}
          <div className="review-scroll" ref={reviewScroll}>
            {!item && selected !== 'new' ? <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="请选择或补录习题" /> :
              <div className="draft">
                <div className="draft-title">
                  <h3>{item ? (item.question_no ? `第 ${item.question_no} 题` : '习题草稿') : '补录习题'}</h3>
                  {item && <Tag color={item.review_status === 'published' ? 'green' : 'default'}>
                    {statuses[item.review_status === 'published' ? item.status : 'draft']}
                  </Tag>}
                  {item?.source.pages.map(number => <button key={number} className="plain-button"
                    onClick={() => { setFigureFocus(undefined); setPage(number) }}>第 {number} 页</button>)}
                </div>
                {item?.possible_duplicate && <Alert type="warning" showIcon message="同一材料的其他执行中有疑似重复题" />}
                {!!item?.warnings.length && <p className="draft-warning">{item.warnings.join(' · ')}</p>}
                <label className="field short-field">题号
                  <Input aria-label="题号" value={draft.question_no ?? ''} placeholder="可选"
                    onChange={event => setDraft(old => ({ ...old, question_no: event.target.value }))} />
                </label>
                <div className="review-fields" role="group" aria-label="习题内容">
                  {Object.entries(fields).map(([name, title]) => (
                    <Button key={name} size="small" type={field === name ? 'primary' : 'default'} aria-pressed={field === name}
                      aria-label={title} autoInsertSpace={false}
                      onClick={() => setField(name as Field)}>{title}</Button>
                  ))}
                </div>
                <div hidden={field !== 'content_html'}>
                  <RichEditor key={draftKey} label="题干" value={draft.content_html} handle={editor}
                    onChange={updateStem} onFillBlank={fillBlank} onLocateFigure={locateFigures}
                    onMoveFigure={move => moveToAnalysis('content_html', move)} />
                </div>
                <div hidden={field !== 'answer_html'}>
                  <RichEditor key={draftKey} label="答案" value={draft.answer_html ?? '<p></p>'} handle={answerEditor}
                    onChange={answer_html => setDraft(old => ({ ...old, answer_html: answer_html === '<p></p>' ? null : answer_html }))}
                    onLocateFigure={locateFigures} onMoveFigure={move => moveToAnalysis('answer_html', move)} />
                </div>
                <div hidden={field !== 'analysis_html'}>
                  <RichEditor key={draftKey} label="解析" value={draft.analysis_html ?? '<p></p>'} handle={analysisEditor}
                    onChange={analysis_html => setDraft(old => ({ ...old, analysis_html: analysis_html === '<p></p>' ? null : analysis_html }))}
                    onLocateFigure={locateFigures} />
                </div>
                <div className="figure-tools">
                  {!!relatedAssets.length && <Select aria-label="从本材料插入配图" placeholder="从本材料插入配图" value={null}
                    showSearch optionFilterProp="label" disabled={busy || draftKey !== itemKey}
                    options={relatedAssets.map(asset => ({ value: asset.id, label: asset.name }))}
                    optionRender={option => <span className="figure-option">
                      <img src={contentUrl(option.data.value)} alt="" loading="lazy" /><span>{option.data.label}</span>
                    </span>}
                    onChange={assetId => {
                      if (assetId) insertAsset(assetId, relatedAssets.find(asset => asset.id === assetId)?.name)
                    }} />}
                  <input type="file" ref={uploadInput} accept="image/png,image/jpeg,image/webp" hidden
                    onChange={event => {
                      const file = event.target.files?.[0]
                      if (file) void uploadFigure(file)
                      event.target.value = ''
                    }} />
                  {run.run.status === 'succeeded' && <Button loading={uploadingFigure} disabled={busy || draftKey !== itemKey}
                    onClick={() => uploadInput.current?.click()}>上传配图</Button>}
                </div>
                <label className="field">标签
                  <Select mode="multiple" aria-label="标签" optionFilterProp="label" placeholder="请选择学科和年级标签" options={selectTags}
                    value={draft.tag_ids ?? []} onChange={tag_ids => setDraft(old => ({ ...old, tag_ids }))} />
                </label>
                <Collapse size="small" ghost items={[{ key: 'issues', label: '错误与备注', children: <Space direction="vertical" className="full-width">
                  <Select mode="multiple" aria-label="错误类型" placeholder="选择错误类型" value={issues}
                    options={Object.entries(errorLabels).map(([value, label]) => ({ value: value as keyof typeof errorLabels, label }))}
                    onChange={setIssues} className="full-width" />
                  <Input.TextArea aria-label="审校备注" placeholder="审校备注" value={note} maxLength={2000}
                    onChange={event => setNote(event.target.value)} />
                </Space> }]} />
                <Space size={4} wrap className="structure-actions">
                  {item?.status === 'draft' && itemsOpen && <>
                    <Button size="small" onMouseDown={event => event.preventDefault()} onClick={split}
                      disabled={busy || field !== 'content_html'}>在光标处拆题</Button>
                    <Button size="small" onClick={merge} disabled={busy || next?.status !== 'draft'}>与下一题合并</Button>
                    <Button size="small" type="text" danger disabled={busy} onClick={() => action(async () => {
                      dataOf(await api.POST('/api/v1/exercises/{identifier}/exclude', {
                        params: { path: { identifier: item.id } }, body: { ...notes(), revision: item.revision },
                      }))
                      setSelected(null)
                    }, '已排除草稿')}>排除草稿</Button>
                  </>}
                </Space>
              </div>}
            {!!run.unassigned.length && <Collapse size="small" className="unassigned" items={[{
              key: 'unassigned', label: `未分配内容（${run.unassigned.length}）`, children:
                <ul>{run.unassigned.map(block => <li key={block.id}>
                  {block.asset_id && <img src={contentUrl(block.asset_id)} alt="未归属配图" />}
                  <div><button className="plain-button" onClick={() => block.box
                    ? locateBox([block.page, ...block.box]) : setPage(block.page)}>第 {block.page} 页</button>
                    <span className="block-text">{block.text || block.caption || (block.asset_id ? '配图' : block.kind)}</span></div>
                  {itemsOpen && <Space size={3}>
                    {block.kind !== 'empty_page' && item && <Button size="small" onClick={() => insertBlock(block)}>{disposition[block.id] === item.id ? '已加入当前题' : '加入当前题'}</Button>}
                    <Button size="small" onClick={() => setDisposition(old => {
                      const updated = { ...old }
                      if (updated[block.id] === 'exclude') delete updated[block.id]
                      else updated[block.id] = 'exclude'
                      return updated
                    })}>{disposition[block.id] === 'exclude' ? '已排除 · 撤销' : '排除'}</Button>
                  </Space>}
                </li>)}</ul>,
            }]} />}
          </div>
          {(item || selected === 'new') && <div className="review-footer">
            <span>{changes ? '有未保存的编辑' : item ? `修订 ${item.revision}` : '新题'}</span>
            <Space>
              <Button loading={busy} onClick={() => action(async () => {
                const saved = await save()
                setSelected(saved.id)
              }, '草稿已保存')}>保存草稿</Button>
              <Button type="primary" icon={<CheckOutlined />} loading={busy} onClick={approve}>确认入库</Button>
            </Space>
          </div>}
        </section>
      </div>
    </section>
  )
}
