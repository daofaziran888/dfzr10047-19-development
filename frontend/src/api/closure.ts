import { fetchJson, request } from './client'

// 闭合阻塞派修：与后端 /api/closure 对应的类型与请求封装

export type FieldError = {
  解析编号: string
  字段名称: string
  原始取值: string
  命中模板: string
}

export type WorkOrder = {
  工单类型: string
  工单号: string
  状态: string
  提交值: string
  经手人: string
  可提交值: boolean
}

export type BlockerRow = {
  原始行号: string
  阻塞类型: string
  字段错误?: FieldError[]
  隔离编号?: string
  失败字段?: string
  失败原因?: string
  隔离状态?: string
  原始行文本?: string
  工单: WorkOrder[]
  接手工单: string | null
}

export type ResolvedRow = {
  原始行号: string
  阻塞类型: string
  办结方式: string
  接手工单: string
  工单类型: string
  确认值: string
  结论: string
  时间: string
  工单: WorkOrder[]
}

export type Receipt = {
  回执编号: string
  工单号: string
  工单类型: string
  原始行号: string
  结论: string
  确认值: string
  接手工单: string
  时间: string
  重复回执: boolean
}

export type DispatchItem = {
  原始行号: string
  阻塞类型: string
  处理状态: string
  隔离编号?: string
  提供值: string
  回执: Receipt | null
}

export type DispatchOrder = {
  id: number
  派修单号: string
  关联批次: string
  派修行范围: string
  受理人: string
  派修时间: string
  办结时间: string
  status: string
  派修明细: DispatchItem[]
}

export type SnapshotRow = {
  原始行号: string
  阻塞类型: string
  字段错误: FieldError[]
  隔离依据: {
    隔离编号: string
    失败字段: string
    失败原因: string
    隔离状态: string
  } | null
}

export type DispatchDetail = DispatchOrder & {
  阻塞快照: SnapshotRow[]
}

export type ClosureBoard = {
  关联批次: string
  批次记录编号: string
  批次状态: string
  status: string
  总行数: string
  成功行数: string
  隔离行数: string
  阻塞行数: number
  可闭合: boolean
  待补字段: BlockerRow[]
  待复核隔离: BlockerRow[]
  已办结: ResolvedRow[]
  派修单: DispatchOrder[]
}

export type ClosureReply = {
  ok: boolean
  message: string
  entry?: (Record<string, unknown> & { 回执?: Receipt | null }) | null
}

async function postClosure(path: string, payload: unknown): Promise<ClosureReply> {
  const response = await request(`/api/closure${path}`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
  return (await response.json()) as ClosureReply
}

export async function fetchClosureBoard(batch: string): Promise<ClosureBoard> {
  return await fetchJson<ClosureBoard>(`/api/closure/blockers?batch=${encodeURIComponent(batch)}`)
}

export async function createDispatch(
  batch: string,
  rows: number[],
  dispatcher: string,
): Promise<ClosureReply> {
  return await postClosure('/dispatch', { batch, rows, dispatcher })
}

export async function fetchDispatchDetail(orderNo: string): Promise<DispatchDetail> {
  return await fetchJson<DispatchDetail>(`/api/closure/dispatch/${encodeURIComponent(orderNo)}`)
}

export async function submitDispatchValue(
  orderNo: string,
  row: number,
  value: string,
): Promise<ClosureReply> {
  return await postClosure(`/dispatch/${encodeURIComponent(orderNo)}/values`, { row, value })
}

export async function createCorrection(
  batch: string,
  row: number,
  field: string,
  submitter: string,
  value?: string,
): Promise<ClosureReply> {
  return await postClosure('/correction', { batch, row, field, submitter, value })
}

export async function submitCorrectionValue(
  orderNo: string,
  value: string,
): Promise<ClosureReply> {
  return await postClosure(`/correction/${encodeURIComponent(orderNo)}/values`, { value })
}

export async function claimIsolation(
  batch: string,
  row: number,
  reviewer: string,
): Promise<ClosureReply> {
  return await postClosure('/claim', { batch, row, reviewer })
}

export async function reinstateIsolation(
  batch: string,
  row: number,
  reviewer: string,
  conclusion: string,
): Promise<ClosureReply> {
  return await postClosure('/reinstate', { batch, row, reviewer, conclusion })
}

export async function closeBatch(batch: string): Promise<ClosureReply> {
  return await postClosure('/close', { batch })
}
