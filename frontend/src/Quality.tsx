import { useCallback, useState } from 'react'
import { Alert, App, Button, Collapse, Empty, InputNumber, Select, Space, Table, Tag } from 'antd'
import { BarChartOutlined, PlusOutlined } from '@ant-design/icons'
import { api, dataOf, dateLabel, errorLabels, messageOf, useLoad, type Evaluation, type Match } from './api'
import { ExerciseHtml } from './Editor'
import { Heading } from './Materials'

const names: Record<string, string> = {
  boundary_precision: '切分精确率', boundary_recall: '切分召回率', formula_accuracy: '公式准确率',
  figure_accuracy: '配图归属正确率', without_edit: '无需内容修改', html_render: 'HTML 渲染率',
  determinism: '确定性一致率', reviewed_completeness: '校验后完整率', active_seconds: '有效操作总时长',
  seconds_median: '每题耗时中位数', seconds_p90: '每题耗时 P90', review_wall_seconds: '校验总用时',
}
const metricState: Record<string, string> = { assessed: '已评估', na: 'N/A', partial: '待补充标注', unassessed: '未评估' }

type Predicted = { key: string; question_no?: string; pages: number[]; content_html: string }
type Standard = { id: string; question_no?: string; source: { pages: number[] }; content_html: string }

function label(list: string[] | undefined) {
  return list?.length ? list.join(' / ') : '无'
}

function countNodes(html: string, selector: string) {
  const document = new DOMParser().parseFromString(html, 'text/html')
  return document.querySelectorAll(selector).length
}

export function Quality() {
  const { message } = App.useApp()
  const load = useCallback(async () => {
    const [sets, reports, runs, materials] = await Promise.all([
      api.GET('/api/v1/evaluation-runs/snapshots'), api.GET('/api/v1/evaluation-runs'),
      api.GET('/api/v1/parse-runs', { params: { query: { include_deleted: true } } }),
      api.GET('/api/v1/resources', { params: { query: { include_deleted: true } } }),
    ])
    return { sets: dataOf(sets), reports: dataOf(reports), runs: dataOf(runs), materials: dataOf(materials) }
  }, [])
  const { value, error, reload } = useLoad(load)
  const [prediction, setPrediction] = useState<string>()
  const [standard, setStandard] = useState<string>()
  const [report, setReport] = useState<Evaluation>()
  const [alignment, setAlignment] = useState<Match[]>()
  const [busy, setBusy] = useState(false)
  const [materialFilter, setMaterialFilter] = useState<string>()
  const [ruleFilter, setRuleFilter] = useState<string>()

  function sourceOf(runId: string) {
    const run = value?.runs.find(row => row.id === runId)
    return value?.materials.find(row => row.id === run?.source_resource_id)
  }

  const selected = value?.sets.predictions.find(row => row.id === prediction)
  const reference = value?.sets.standards.find(row => row.id === standard)
  const predictions = (selected?.payload.candidates as Predicted[] | undefined) ?? []
  const standards = (reference?.payload.exercises as Standard[] | undefined) ?? []
  const predictionOptions = predictions.map(item => ({ value: item.key, label: `${item.key} · 第 ${item.question_no ?? '?'} 题` }))
  const standardOptions = standards.map((item, index) => ({ value: item.id, label: `标准题 ${item.question_no ?? index + 1}` }))

  async function compare(matches?: Match[]) {
    if (!prediction || !standard) return
    setBusy(true)
    try {
      const evaluation = dataOf(await api.POST('/api/v1/evaluation-runs', { body: {
        prediction_snapshot_id: prediction, ground_truth_snapshot_id: standard, matches,
      } }))
      setReport(evaluation)
      setAlignment(evaluation.details.matches as Match[])
      reload()
      if (matches) void message.success('已保存评估')
    } catch (err) {
      void message.error(messageOf(err))
    } finally {
      setBusy(false)
    }
  }

  function update(index: number, fields: Partial<Match>) {
    setAlignment(old => old?.map((match, position) => position === index ? { ...match, ...fields } : match))
  }

  function open(row: Evaluation) {
    setReport(row)
    setPrediction(row.prediction_snapshot_id)
    setStandard(row.ground_truth_snapshot_id)
    setAlignment(row.details.matches as Match[])
  }

  function reset() {
    setReport(undefined)
    setAlignment(undefined)
  }

  const reportRows = (value?.reports ?? []).filter(row =>
    (!materialFilter || row.details.source === materialFilter) && (!ruleFilter || row.details.rule_version === ruleFilter))
  const currentSource = selected && sourceOf(selected.parse_run_id)
  const matches = alignment ?? []
  const optionsBool = [{ label: '正确', value: 'yes' }, { label: '有误', value: 'no' }]
  const flag = (value?: boolean | null) => value == null ? undefined : value ? 'yes' : 'no'

  return <section className="page quality-page">
    <Heading title="质量评估" caption="把自动候选与人工标准配对，追踪切题和识别质量。" />
    {error && <Alert showIcon type="error" message={error} />}
    <div className="filters">
      <Select className="snapshot-select" aria-label="自动快照" placeholder="选择自动快照" value={prediction}
        options={(value?.sets.predictions ?? []).map(row => ({
          label: `${sourceOf(row.parse_run_id)?.original_name ?? row.parse_run_id.slice(0, 8)} · ${dateLabel(row.created_at)}`, value: row.id,
        }))} onChange={id => { setPrediction(id); setStandard(undefined); reset() }} />
      <Select className="snapshot-select" aria-label="人工标准" placeholder="选择同一材料的人工标准" value={standard}
        options={(value?.sets.standards ?? []).filter(row => !currentSource || sourceOf(row.parse_run_id)?.sha256 === currentSource.sha256)
          .map(row => ({
            label: `${sourceOf(row.parse_run_id)?.original_name ?? row.parse_run_id.slice(0, 8)} · ${dateLabel(row.created_at)}`, value: row.id,
          }))} onChange={id => { setStandard(id); reset() }} />
      <Button type="primary" icon={<BarChartOutlined />} loading={busy} disabled={!prediction || !standard}
        onClick={() => compare()}>生成配对</Button>
    </div>
    {report && <div className="quality-results">
      <div className="section-heading"><h2>评估结果</h2><Space>
        <a href={`/api/v1/evaluation-runs/${report.id}/export?format=json`} download="evaluation.json">导出 JSON</a>
        <a href={`/api/v1/evaluation-runs/${report.id}/export?format=csv`} download>导出 CSV</a>
      </Space></div>
      <div className="metrics">
        {Object.entries(report.metrics).map(([key, raw]) => {
          const item = typeof raw === 'object' && raw !== null
            ? raw as { value: number | null; status: string; correct: number | null; total: number } : undefined
          return <div key={key}><span>{names[key] ?? key}</span><strong>
            {item ? item.value == null ? metricState[item.status] : `${(item.value * 100).toFixed(1)}%`
              : raw == null ? '未评估' : `${String(raw)} 秒`}
          </strong>{item && <small>{item.correct ?? '—'} / {item.total}</small>}</div>
        })}
      </div>
      {Object.keys((report.details.errors as object) ?? {}).length > 0 && <Space wrap className="errors-summary">
        {Object.entries(report.details.errors as Record<string, number>).map(([key, number]) =>
          <Tag key={key}>{errorLabels[key as keyof typeof errorLabels] ?? key} · {number}</Tag>)}
      </Space>}
      <div className="section-heading"><h2>配对标注</h2><Space>
        <Button icon={<PlusOutlined />} onClick={() => setAlignment(old => [...(old ?? []), {}])}>新增配对</Button>
        <Button type="primary" loading={busy} onClick={() => compare(matches)}>保存标注并评估</Button>
      </Space></div>
      <Collapse items={matches.map((match, index) => {
        const sources = predictions.filter(item => match.predicted_keys?.includes(item.key))
        const targets = standards.filter(item => match.ground_truth_ids?.includes(item.id))
        const formula = targets.reduce((total, item) => total + countNodes(item.content_html, '[data-latex]'), 0)
        const figures = targets.reduce((total, item) => total + countNodes(item.content_html, 'img'), 0)
        return {
          key: index,
          label: `自动 ${label(match.predicted_keys)} ↔ 标准 ${label(targets.map(item => item.question_no ?? item.id.slice(0, 6)))}`,
          children: <div className="alignment">
            <div className="alignment-sources">
              <article><h3>自动候选</h3>
                <Select mode="multiple" aria-label="候选题" optionFilterProp="label" options={predictionOptions} value={match.predicted_keys ?? []}
                  onChange={predicted_keys => update(index, { predicted_keys, boundary_correct: undefined, formula: undefined, figure: undefined })} />
                {sources.map(item => <ExerciseHtml key={item.key} html={item.content_html} />)}
              </article>
              <article><h3>人工标准</h3>
                <Select mode="multiple" aria-label="标准题" optionFilterProp="label" options={standardOptions} value={match.ground_truth_ids ?? []}
                  onChange={ground_truth_ids => update(index, { ground_truth_ids, boundary_correct: undefined, formula: undefined, figure: undefined, reviewed_complete_count: undefined })} />
                {targets.map(item => <ExerciseHtml key={item.id} html={item.content_html} />)}
              </article>
            </div>
            <Space wrap>
              {sources.length === 1 && targets.length === 1 && <Select aria-label="边界正确性" placeholder="判断边界" allowClear
                options={optionsBool} value={flag(match.boundary_correct)}
                onChange={value => update(index, { boundary_correct: value == null ? null : value === 'yes' })} />}
              {sources.length > 0 && targets.length > 0 && <>
                <Select aria-label="内容正确性" placeholder="判断内容" allowClear options={optionsBool} value={flag(match.content_correct)}
                  onChange={value => update(index, { content_correct: value == null ? null : value === 'yes' })} />
                {formula > 0 && <label>正确公式 / {formula} <InputNumber min={0} max={formula} value={match.formula?.correct}
                  onChange={correct => update(index, { formula: correct == null ? null : { correct, total: formula } })} /></label>}
                {figures > 0 && <label>正确配图 / {figures} <InputNumber min={0} max={figures} value={match.figure?.correct}
                  onChange={correct => update(index, { figure: correct == null ? null : { correct, total: figures } })} /></label>}
              </>}
              {targets.length > 0 && <label>校验后完整题 / {targets.length} <InputNumber min={0} max={targets.length}
                value={match.reviewed_complete_count} onChange={reviewed_complete_count => update(index, { reviewed_complete_count })} /></label>}
              {sources.length > 0 && <Select aria-label="渲染正确性" placeholder="判断渲染" allowClear options={optionsBool} value={flag(match.render_correct)}
                onChange={value => update(index, { render_correct: value == null ? null : value === 'yes' })} />}
              <Select mode="multiple" aria-label="配对错误" placeholder="标记错误" options={Object.entries(errorLabels).map(([value, label]) => ({ value, label }))}
                value={match.error_types ?? []} onChange={error_types => update(index, { error_types })} />
              <Button type="text" danger onClick={() => setAlignment(items => items?.filter((_, position) => position !== index))}>移除配对</Button>
            </Space>
          </div>,
        }
      })} />
    </div>}
    <div className="section-heading"><h2>历史评估</h2><Space wrap>
      <Select placeholder="按材料筛选" aria-label="按材料筛选" allowClear value={materialFilter} onChange={setMaterialFilter}
        options={[...new Set((value?.reports ?? []).map(row => String(row.details.source)))].map(value => ({ value, label: value }))} />
      <Select placeholder="按规则筛选" aria-label="按规则筛选" allowClear value={ruleFilter} onChange={setRuleFilter}
        options={[...new Set((value?.reports ?? []).map(row => String(row.details.rule_version)))].map(value => ({ value, label: value }))} />
    </Space></div>
    <Table rowKey="id" dataSource={reportRows} locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无评估记录" /> }}
      pagination={{ pageSize: 12, hideOnSinglePage: true }}
      columns={[
        { title: '材料', render: (_, item) => String(item.details.source) },
        { title: '规则版本', render: (_, item) => String(item.details.rule_version) },
        { title: '生成时间', dataIndex: 'created_at', render: dateLabel },
        { title: '状态', render: (_, item) => item.details.assessed ? '已标注' : '待标注' },
        { title: '操作', render: (_, item) => <Button type="link" onClick={() => open(item)}>查看评估</Button> },
      ]} />
  </section>
}
