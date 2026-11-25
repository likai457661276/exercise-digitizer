import createClient from 'openapi-fetch'
import { useCallback, useEffect, useState } from 'react'
import type { components, paths } from './schema'

export const api = createClient<paths>()
export type Schema = components['schemas']
export type Material = Schema['ResourceOut']
export type Run = Schema['RunOut']
export type Exercise = Schema['ExerciseOut']
export type Tag = Schema['TagOut']
export type Draft = Schema['DraftFields']
export type ReviewNote = Pick<Schema['RevisionIn'], 'note' | 'error_types' | 'duration_seconds'>
export type Evaluation = Schema['EvaluationOut']
export type Match = Schema['MatchIn']

export const categories: Record<Tag['category'], string> = {
  subject: '学科', stage: '学段', grade: '年级', knowledge: '知识点', type: '题型', difficulty: '难度',
}
export const errorLabels = {
  missing: '漏题', duplicate: '重复题', boundary: '边界', text: '文字',
  formula: '公式', figure: '配图', asset: '附件', render: '渲染',
} as const
export const statuses: Record<string, string> = {
  queued: '等待解析', submitting: '正在提交', parsing: 'OCR 识别中',
  downloading: '下载结果', processing: '正在切题', succeeded: '待校验',
  failed: '解析失败', draft: '待审核', approved: '已入库', archived: '已归档',
}
export const pendingRun = (run: Run) => !['succeeded', 'failed'].includes(run.status)
export const contentUrl = (id: string) => `/api/v1/resources/${id}/content`

export function dataOf<T>(result: { data?: T; error?: unknown; response: Response }): T {
  if (result.data !== undefined && result.response.ok) return result.data
  const error = (result.error ?? {}) as Partial<Schema['ErrorResponse']>
  throw new Error(error.message ?? `请求失败（${result.response.status}）`)
}

export function messageOf(error: unknown) {
  return error instanceof Error ? error.message : '请求失败'
}

export function dateLabel(value: string) {
  return new Intl.DateTimeFormat('zh-CN', {
    month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false,
  }).format(new Date(value))
}

export function sizeLabel(size: number) {
  return size >= 1048576 ? `${(size / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(size / 1024))} KB`
}

export function useLoad<T>(load: () => Promise<T>, poll = 0) {
  const [value, setValue] = useState<T>()
  const [error, setError] = useState<string>()
  const [revision, setRevision] = useState(0)
  const reload = useCallback(() => setRevision(current => current + 1), [])
  useEffect(() => {
    let active = true
    let running = false
    async function fetchValue() {
      if (running) return
      running = true
      try {
        const result = await load()
        if (active) {
          setValue(result)
          setError(undefined)
        }
      } catch (err) {
        if (active) setError(messageOf(err))
      } finally {
        running = false
      }
    }
    void fetchValue()
    const timer = poll ? window.setInterval(fetchValue, poll) : undefined
    return () => {
      active = false
      window.clearInterval(timer)
    }
  }, [load, poll, revision])
  return { value, error, reload }
}
