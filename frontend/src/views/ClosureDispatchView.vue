<template>
  <section class="page" data-module="closure_dispatch">
    <header class="page-head">
      <div>
        <h2>闭合阻塞清单 · {{ batch }}</h2>
        <p class="page-desc">
          服务端核对真实缺字段与待复核隔离行；派修后按实际回补原行继续闭合，缺字段不计作未复核隔离。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn" type="button" @click="backToBatch">返回解析批次</button>
        <button class="btn" type="button" @click="reload">刷新清单</button>
        <button class="btn primary" data-testid="close-batch" type="button" :disabled="!board" @click="doClose">
          闭合批次
        </button>
      </div>
    </header>

    <template v-if="board">
      <div class="stat-row">
        <article class="stat-card">
          <span class="stat-label">批次记录 / 状态</span>
          <strong class="stat-value">{{ board.批次记录编号 }} · {{ board.status }}</strong>
        </article>
        <article class="stat-card">
          <span class="stat-label">总行数 / 成功 / 隔离</span>
          <strong class="stat-value">{{ board.总行数 }} / {{ board.成功行数 }} / {{ board.隔离行数 }}</strong>
        </article>
        <article class="stat-card">
          <span class="stat-label">阻塞行数</span>
          <strong class="stat-value">{{ board.阻塞行数 }}</strong>
        </article>
        <article class="stat-card">
          <span class="stat-label">可闭合</span>
          <strong class="stat-value">{{ board.可闭合 ? '是' : '否' }}</strong>
        </article>
      </div>

      <p v-if="message" class="board-message" :class="{ 'error-text': messageIsError }">{{ message }}</p>
      <p v-if="receipt" class="receipt-banner" data-testid="receipt">
        回执 {{ receipt.回执编号 }}：{{ receipt.工单类型 }}工单 {{ receipt.工单号 }} 第 {{ receipt.原始行号 }} 行
        → <strong>{{ receipt.结论 }}</strong>
        <template v-if="receipt.结论 === '已确认'">（确认值 {{ receipt.确认值 }}）</template>
        <template v-else-if="receipt.结论 === '被接手'">（该行已由 {{ receipt.接手工单 }} 确认值 {{ receipt.确认值 }}）</template>
        <span v-if="receipt.重复回执">（重复回执，未重复应用）</span>
      </p>

      <section class="board-section">
        <h3>待补字段（缺字段原行）</h3>
        <table class="data-table">
          <thead>
            <tr>
              <th>派修</th><th>原始行号</th><th>字段错误</th><th>竞争工单</th><th>接手工单</th><th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in board.待补字段" :key="row.原始行号" :data-testid="`field-row-${row.原始行号}`">
              <td>
                <input v-model="selectedRows" type="checkbox" :value="Number(row.原始行号)"
                       :data-testid="`pick-${row.原始行号}`" />
              </td>
              <td>{{ row.原始行号 }}</td>
              <td>
                <div v-for="f in row.字段错误 ?? []" :key="f.解析编号">
                  {{ f.字段名称 }}（原始取值：{{ f.原始取值 || '空' }} · {{ f.解析编号 }}）
                </div>
              </td>
              <td>
                <span v-for="w in row.工单" :key="w.工单号" class="order-chip" :class="chipClass(w.状态)">
                  {{ w.工单类型 }} {{ w.工单号 }} · {{ w.状态 }}<template v-if="w.提交值"> · 值 {{ w.提交值 }}</template>
                </span>
                <span v-if="!row.工单.length">—</span>
              </td>
              <td>{{ row.接手工单 ?? '—' }}</td>
              <td class="row-actions">
                <button class="link" type="button" :data-testid="`new-correction-${row.原始行号}`"
                        @click="openCorrectionModal(row)">登记补正单</button>
                <button v-for="w in row.工单.filter((x) => x.可提交值)" :key="w.工单号" class="link" type="button"
                        :data-testid="`submit-${w.工单号}`" @click="openValueModal(row, w)">提交值</button>
              </td>
            </tr>
            <tr v-if="!board.待补字段.length">
              <td colspan="6" class="empty-state">没有待补字段的原行</td>
            </tr>
          </tbody>
        </table>
      </section>

      <section class="board-section">
        <h3>已有隔离（待复核原行）</h3>
        <table class="data-table">
          <thead>
            <tr>
              <th>派修</th><th>原始行号</th><th>隔离编号</th><th>隔离依据</th><th>隔离状态</th><th>竞争工单</th><th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in board.待复核隔离" :key="row.原始行号" :data-testid="`quar-row-${row.原始行号}`">
              <td>
                <input v-model="selectedRows" type="checkbox" :value="Number(row.原始行号)"
                       :data-testid="`pick-${row.原始行号}`" />
              </td>
              <td>{{ row.原始行号 }}</td>
              <td>{{ row.隔离编号 }}</td>
              <td>{{ row.失败字段 }}：{{ row.失败原因 }}</td>
              <td>{{ row.隔离状态 }}</td>
              <td>
                <span v-for="w in row.工单" :key="w.工单号" class="order-chip" :class="chipClass(w.状态)">
                  {{ w.工单类型 }} {{ w.工单号 }} · {{ w.状态 }}
                </span>
                <span v-if="!row.工单.length">—</span>
              </td>
              <td class="row-actions">
                <button v-if="row.隔离状态 === '已隔离'" class="link" type="button"
                        :data-testid="`claim-${row.原始行号}`" @click="openIsolationModal(row, 'claim')">领办复核</button>
                <button class="link" type="button" :data-testid="`reinstate-${row.原始行号}`"
                        @click="openIsolationModal(row, 'reinstate')">回补批次</button>
              </td>
            </tr>
            <tr v-if="!board.待复核隔离.length">
              <td colspan="7" class="empty-state">没有待复核的隔离行</td>
            </tr>
          </tbody>
        </table>
      </section>

      <section class="board-section">
        <h3>已办结（回补结论同步）</h3>
        <table class="data-table">
          <thead>
            <tr><th>原始行号</th><th>阻塞类型</th><th>办结方式</th><th>接手工单</th><th>结论</th><th>操作</th></tr>
          </thead>
          <tbody>
            <tr v-for="row in board.已办结" :key="`${row.阻塞类型}-${row.原始行号}`" :data-testid="`done-row-${row.原始行号}`">
              <td>{{ row.原始行号 }}</td>
              <td>{{ row.阻塞类型 }}</td>
              <td>{{ row.办结方式 }}</td>
              <td>{{ row.接手工单 }}</td>
              <td>{{ row.结论 }}<template v-if="row.时间">（{{ row.时间 }}）</template></td>
              <td class="row-actions">
                <button class="link" type="button" :data-testid="`evidence-${row.原始行号}`"
                        @click="openEvidence(row)">查看回补证据</button>
              </td>
            </tr>
            <tr v-if="!board.已办结.length">
              <td colspan="6" class="empty-state">暂无已办结行</td>
            </tr>
          </tbody>
        </table>
      </section>

      <section class="board-section">
        <h3>派修单</h3>
        <form class="filter-bar" @submit.prevent="doCreateDispatch">
          <label class="filter-item">
            <span>受理人</span>
            <input v-model="dispatcher" data-testid="dispatcher" placeholder="值班员" />
          </label>
          <button class="btn primary" data-testid="create-dispatch" type="submit" :disabled="!selectedRows.length">
            发起派修（已选 {{ selectedRows.length }} 行，交给坏行隔离）
          </button>
        </form>
        <table class="data-table">
          <thead>
            <tr><th>派修单号</th><th>行范围</th><th>受理人</th><th>状态</th><th>派修时间</th><th>明细</th><th>操作</th></tr>
          </thead>
          <tbody>
            <tr v-for="order in board.派修单" :key="order.派修单号" :data-testid="`dispatch-${order.派修单号}`">
              <td>{{ order.派修单号 }}</td>
              <td>{{ order.派修行范围 }}</td>
              <td>{{ order.受理人 }}</td>
              <td>{{ order.status }}</td>
              <td>{{ order.派修时间 }}</td>
              <td>
                <span v-for="item in order.派修明细" :key="item.原始行号" class="order-chip"
                      :class="chipClass(item.处理状态)">
                  第{{ item.原始行号 }}行 · {{ item.处理状态 }}<template v-if="item.提供值"> · 值 {{ item.提供值 }}</template>
                </span>
              </td>
              <td class="row-actions">
                <button class="link" type="button" :data-testid="`snapshot-${order.派修单号}`"
                        @click="openSnapshot(order.派修单号)">回查快照</button>
              </td>
            </tr>
            <tr v-if="!board.派修单.length">
              <td colspan="7" class="empty-state">暂无派修单，勾选阻塞行后发起派修</td>
            </tr>
          </tbody>
        </table>
      </section>
    </template>
    <p v-else class="board-message" :class="{ 'error-text': messageIsError }">{{ message || '清单加载中…' }}</p>

    <div v-if="correctionModal" class="modal-backdrop" data-testid="correction-modal">
      <form class="modal" @submit.prevent="submitCorrection">
        <h3>登记字段补正单 · 第 {{ correctionModal.row.原始行号 }} 行</h3>
        <label class="create-field">
          <span>待补字段</span>
          <select v-model="correctionModal.field" data-testid="correction-field">
            <option v-for="f in correctionModal.row.字段错误 ?? []" :key="f.字段名称" :value="f.字段名称">
              {{ f.字段名称 }}（原始取值：{{ f.原始取值 || '空' }}）
            </option>
          </select>
        </label>
        <label class="create-field">
          <span>提交人</span>
          <input v-model="correctionModal.submitter" data-testid="correction-submitter" required />
        </label>
        <label class="create-field">
          <span>补正值（可留空，登记后再提交）</span>
          <input v-model="correctionModal.value" data-testid="correction-value" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="correctionModal = null">取消</button>
          <button class="btn primary" data-testid="correction-submit" type="submit">登记补正单</button>
        </div>
      </form>
    </div>

    <div v-if="valueModal" class="modal-backdrop" data-testid="value-modal">
      <form class="modal" @submit.prevent="submitValue">
        <h3>提交修订值 · 第 {{ valueModal.row.原始行号 }} 行</h3>
        <p class="page-desc">
          {{ valueModal.workOrder.工单类型 }}工单 {{ valueModal.workOrder.工单号 }}；
          同一原行只确认一个合法修订值，后到的工单将被接手。
        </p>
        <label class="create-field">
          <span>修订值</span>
          <input v-model="valueModal.value" data-testid="value-input" required />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="valueModal = null">取消</button>
          <button class="btn primary" data-testid="value-submit" type="submit">提交修订值</button>
        </div>
      </form>
    </div>

    <div v-if="isolationModal" class="modal-backdrop" data-testid="isolation-modal">
      <form class="modal" @submit.prevent="submitIsolation">
        <h3>
          {{ isolationModal.mode === 'claim' ? '领办隔离复核' : '隔离回补批次' }} · 第 {{ isolationModal.row.原始行号 }} 行
        </h3>
        <p class="page-desc">
          隔离编号 {{ isolationModal.row.隔离编号 }}；{{ isolationModal.row.失败字段 }}：{{ isolationModal.row.失败原因 }}
        </p>
        <label class="create-field">
          <span>复核人</span>
          <input v-model="isolationModal.reviewer" data-testid="isolation-reviewer" required />
        </label>
        <label v-if="isolationModal.mode === 'reinstate'" class="create-field">
          <span>复核结论</span>
          <input v-model="isolationModal.conclusion" data-testid="isolation-conclusion" required />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="isolationModal = null">取消</button>
          <button class="btn primary" data-testid="isolation-submit" type="submit">
            {{ isolationModal.mode === 'claim' ? '确认领办' : '确认回补' }}
          </button>
        </div>
      </form>
    </div>

    <div v-if="evidenceModal" class="modal-backdrop" data-testid="evidence-modal">
      <div class="modal">
        <h3>回补证据 · 第 {{ evidenceModal.原始行号 }} 行（{{ evidenceModal.办结方式 }}）</h3>
        <dl class="evidence-list">
          <dt>接手工单</dt><dd>{{ evidenceModal.接手工单 }}（{{ evidenceModal.工单类型 }}）</dd>
          <dt>办结结论</dt><dd>{{ evidenceModal.结论 }}</dd>
          <dt v-if="evidenceModal.确认值">确认值</dt><dd v-if="evidenceModal.确认值">{{ evidenceModal.确认值 }}</dd>
          <dt v-if="evidenceModal.时间">办结时间</dt><dd v-if="evidenceModal.时间">{{ evidenceModal.时间 }}</dd>
        </dl>
        <h4>该行的全部工单选择</h4>
        <table class="data-table">
          <thead><tr><th>工单类型</th><th>工单号</th><th>状态</th><th>提交值</th><th>经手人</th></tr></thead>
          <tbody>
            <tr v-for="w in evidenceModal.工单" :key="w.工单号">
              <td>{{ w.工单类型 }}</td><td>{{ w.工单号 }}</td><td>{{ w.状态 }}</td>
              <td>{{ w.提交值 || '—' }}</td><td>{{ w.经手人 }}</td>
            </tr>
          </tbody>
        </table>
        <div class="page-actions">
          <button class="btn" type="button" @click="evidenceModal = null">关闭</button>
        </div>
      </div>
    </div>

    <div v-if="snapshotModal" class="modal-backdrop" data-testid="snapshot-modal">
      <div class="modal">
        <h3>派修单回查 · {{ snapshotModal.派修单号 }}</h3>
        <p class="page-desc">打开时的字段错误与隔离依据，后来的修复不改写原发现。</p>
        <table class="data-table">
          <thead><tr><th>原始行号</th><th>阻塞类型</th><th>打开时的依据</th><th>当前处理</th></tr></thead>
          <tbody>
            <tr v-for="snap in snapshotModal.阻塞快照" :key="snap.原始行号">
              <td>{{ snap.原始行号 }}</td>
              <td>{{ snap.阻塞类型 }}</td>
              <td>
                <template v-if="snap.阻塞类型 === '缺字段'">
                  <div v-for="f in snap.字段错误" :key="f.解析编号">
                    字段 {{ f.字段名称 }} 解析失败（原始取值：{{ f.原始取值 || '空' }} · {{ f.解析编号 }}）
                  </div>
                </template>
                <template v-else>
                  隔离 {{ snap.隔离依据?.隔离编号 }}：{{ snap.隔离依据?.失败原因 }}（{{ snap.隔离依据?.隔离状态 }}）
                </template>
              </td>
              <td>
                <span v-for="item in itemsOf(snapshotModal, snap.原始行号)" :key="item.原始行号" class="order-chip"
                      :class="chipClass(item.处理状态)">
                  {{ item.处理状态 }}<template v-if="item.提供值"> · 值 {{ item.提供值 }}</template>
                </span>
              </td>
            </tr>
          </tbody>
        </table>
        <div class="page-actions">
          <button class="btn" type="button" @click="snapshotModal = null">关闭</button>
        </div>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import {
  claimIsolation,
  closeBatch,
  createCorrection,
  createDispatch,
  fetchClosureBoard,
  fetchDispatchDetail,
  reinstateIsolation,
  submitCorrectionValue,
  submitDispatchValue,
} from '@/api/closure'
import type {
  BlockerRow,
  ClosureBoard,
  DispatchDetail,
  DispatchOrder,
  Receipt,
  ResolvedRow,
  WorkOrder,
} from '@/api/closure'

const props = defineProps<{ batch: string }>()
const router = useRouter()

const board = ref<ClosureBoard | null>(null)
const message = ref('')
const messageIsError = ref(false)
const receipt = ref<Receipt | null>(null)
const dispatcher = ref('值班员')
const selectedRows = ref<number[]>([])

const correctionModal = ref<{ row: BlockerRow; field: string; submitter: string; value: string } | null>(null)
const valueModal = ref<{ row: BlockerRow; workOrder: WorkOrder; value: string } | null>(null)
const isolationModal = ref<{ row: BlockerRow; mode: 'claim' | 'reinstate'; reviewer: string; conclusion: string } | null>(null)
const evidenceModal = ref<ResolvedRow | null>(null)
const snapshotModal = ref<DispatchDetail | null>(null)

function chipClass(status: string): string {
  if (['已确认', '已回补', '已办结'].includes(status)) return 'chip-ok'
  if (['被接手', '已废弃', '已作废'].includes(status)) return 'chip-muted'
  return 'chip-pending'
}

function notify(text: string, isError = false) {
  message.value = text
  messageIsError.value = isError
}

async function reload() {
  try {
    board.value = await fetchClosureBoard(props.batch)
  } catch (error) {
    notify(error instanceof Error ? error.message : '闭合阻塞清单读取失败', true)
  }
}

function backToBatch() {
  void router.push('/parse_batch')
}

async function doCreateDispatch() {
  receipt.value = null
  try {
    const result = await createDispatch(props.batch, selectedRows.value, dispatcher.value)
    notify(result.message, !result.ok)
    if (result.ok) {
      selectedRows.value = []
      await reload()
    }
  } catch (error) {
    notify(error instanceof Error ? error.message : '派修失败', true)
  }
}

function openCorrectionModal(row: BlockerRow) {
  const first = row.字段错误?.[0]
  correctionModal.value = {
    row,
    field: first?.字段名称 ?? '',
    submitter: '另一班',
    value: '',
  }
}

async function submitCorrection() {
  const modal = correctionModal.value
  if (!modal) return
  receipt.value = null
  try {
    const result = await createCorrection(
      props.batch, Number(modal.row.原始行号), modal.field, modal.submitter,
      modal.value || undefined)
    notify(result.message, !result.ok)
    if (result.entry?.回执) receipt.value = result.entry.回执
    if (result.ok) {
      correctionModal.value = null
      await reload()
    }
  } catch (error) {
    notify(error instanceof Error ? error.message : '登记补正单失败', true)
  }
}

function openValueModal(row: BlockerRow, workOrder: WorkOrder) {
  valueModal.value = { row, workOrder, value: '' }
}

async function submitValue() {
  const modal = valueModal.value
  if (!modal) return
  receipt.value = null
  try {
    const rowNum = Number(modal.row.原始行号)
    const result = modal.workOrder.工单类型 === '派修'
      ? await submitDispatchValue(modal.workOrder.工单号, rowNum, modal.value)
      : await submitCorrectionValue(modal.workOrder.工单号, modal.value)
    notify(result.message, !result.ok)
    if (result.entry?.回执) receipt.value = result.entry.回执
    if (result.ok) {
      valueModal.value = null
      await reload()
    }
  } catch (error) {
    notify(error instanceof Error ? error.message : '提交修订值失败', true)
  }
}

function openIsolationModal(row: BlockerRow, mode: 'claim' | 'reinstate') {
  isolationModal.value = { row, mode, reviewer: '复核员', conclusion: '' }
}

async function submitIsolation() {
  const modal = isolationModal.value
  if (!modal) return
  receipt.value = null
  const rowNum = Number(modal.row.原始行号)
  try {
    const result = modal.mode === 'claim'
      ? await claimIsolation(props.batch, rowNum, modal.reviewer)
      : await reinstateIsolation(props.batch, rowNum, modal.reviewer, modal.conclusion)
    notify(result.message, !result.ok)
    if (result.ok) {
      isolationModal.value = null
      await reload()
    }
  } catch (error) {
    notify(error instanceof Error ? error.message : '隔离处理失败', true)
  }
}

function openEvidence(row: ResolvedRow) {
  evidenceModal.value = row
}

async function openSnapshot(orderNo: string) {
  try {
    snapshotModal.value = await fetchDispatchDetail(orderNo)
  } catch (error) {
    notify(error instanceof Error ? error.message : '派修单回查失败', true)
  }
}

function itemsOf(order: DispatchOrder, rowNum: string) {
  return order.派修明细.filter((item) => item.原始行号 === rowNum)
}

async function doClose() {
  receipt.value = null
  try {
    const result = await closeBatch(props.batch)
    notify(result.message, !result.ok)
    await reload()
  } catch (error) {
    notify(error instanceof Error ? error.message : '闭合批次失败', true)
  }
}

onMounted(reload)
</script>
