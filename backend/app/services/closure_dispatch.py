"""闭合派修领域服务：核对闭合阻塞清单、流转派修单并仲裁字段补正，产出派修单数据集。

核心行为：
- 闭合阻塞清单按投递批次核对真实缺字段（字段解析部分失败）与待复核隔离行，
  两类阻塞分开呈现，缺字段本身不计作另一条未复核隔离
- 派修单把阻塞原行范围交给坏行隔离处理，打开时的字段错误与隔离依据留快照，
  后来的修复不改写原发现
- 同一原行的派修单与字段补正单可提交不同的合法修订值，服务端只确认一个值，
  其余工单被接手但保留提交记录；回执重放不重复生效
- 坏行隔离从阻塞清单领办当前仍隔离的原行并回补，字段解析的实际补正同步
  刷新批次计数，回补结论回写闭合清单供继续闭合。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.parse_batch import ParseBatchService, field_blockers_of
from app.services.row_quarantine import RowQuarantineService
from app.store import store

CORRECTION_MODULE = "field_correction"

# 数值型字段名特征：这些字段的修订值必须是合法数字
NUMERIC_HINTS = ("amount", "value", "bytes", "count", "price", "qty", "num")
NUMERIC_HINTS_CN = ("金额", "数量", "单价", "总额")

# 派修明细处理状态
ITEM_OPEN_FIELD = "待提交"      # 缺字段行：等待提交修订值
ITEM_OPEN_QUAR = "待领办"       # 隔离行：等待坏行隔离领办
ITEM_CLAIMED = "已领办"
ITEM_CONFIRMED = "已确认"
ITEM_TAKEN_OVER = "被接手"
ITEM_REINSTATED = "已回补"
ITEM_DONE_STATES = (ITEM_CONFIRMED, ITEM_TAKEN_OVER, ITEM_REINSTATED)


class ClosureDispatchService(BaseModuleService):
    MODULE = "closure_dispatch"
    ENTITY = "派修单"
    OPERATION_TERM = "派修"
    LIST_FIELDS = ["派修单号", "关联批次", "派修行范围", "受理人", "派修时间", "办结时间"]
    REQUIRED_FIELDS = ["派修单号", "关联批次", "派修行范围"]
    STATUS_ORDER = ["已受理", "已办结", "已作废"]
    ACTION_RULES: dict[str, str] = {}
    NEGATIVE_ACTIONS = ["作废派修"]

    def __init__(self) -> None:
        self._batch = ParseBatchService()
        self._quarantine = RowQuarantineService()

    # ------------------------------------------------------------------
    # 基础查询
    # ------------------------------------------------------------------
    def _orders(self) -> list[dict[str, Any]]:
        return store.rows(self.MODULE)

    def _corrections(self) -> list[dict[str, Any]]:
        return store.rows(CORRECTION_MODULE)

    def _find_order(self, order_no: str) -> dict[str, Any] | None:
        for order in self._orders():
            if order.get("派修单号") == order_no:
                return order
        return None

    def _find_correction(self, order_no: str) -> dict[str, Any] | None:
        for correction in self._corrections():
            if correction.get("补正单号") == order_no:
                return correction
        return None

    @staticmethod
    def _active_quarantine(intake_batch: str) -> list[dict[str, Any]]:
        """当前仍隔离（未复核）的原行：已隔离或复核中。"""
        return [
            r for r in store.rows("row_quarantine")
            if r.get("关联批次") == intake_batch
            and r.get("status") in ("已隔离", "复核中")
        ]

    @staticmethod
    def _failed_parse_rows(intake_batch: str, row_num: str) -> list[dict[str, Any]]:
        return [
            r for r in store.rows("field_parse")
            if r.get("关联批次") == intake_batch
            and str(r.get("解析行号")) == str(row_num)
            and r.get("status") == "部分失败"
        ]

    # ------------------------------------------------------------------
    # 工单视图：同一原行的补正单与派修明细都算作竞争工单
    # ------------------------------------------------------------------
    def _work_orders_of(self, intake_batch: str, row_num: str) -> list[dict[str, Any]]:
        orders: list[dict[str, Any]] = []
        for correction in self._corrections():
            if (correction.get("关联批次") == intake_batch
                    and str(correction.get("原始行号")) == str(row_num)):
                orders.append({
                    "工单类型": "字段补正",
                    "工单号": correction.get("补正单号"),
                    "状态": correction.get("status"),
                    "提交值": correction.get("补正值") or "",
                    "经手人": correction.get("提交人") or "",
                    "可提交值": correction.get("status") == "待确认",
                })
        for order in self._orders():
            if order.get("关联批次") != intake_batch or order.get("status") == "已作废":
                continue
            for item in order.get("派修明细") or []:
                if str(item.get("原始行号")) == str(row_num):
                    orders.append({
                        "工单类型": "派修",
                        "工单号": order.get("派修单号"),
                        "状态": item.get("处理状态"),
                        "提交值": item.get("提供值") or "",
                        "经手人": order.get("受理人") or "",
                        "可提交值": (
                            item.get("阻塞类型") == "缺字段"
                            and item.get("处理状态") == ITEM_OPEN_FIELD
                        ),
                    })
        return orders

    def _confirmed_of(self, intake_batch: str, row_num: str) -> dict[str, Any] | None:
        """服务端已确认接手该原行的工单（每行至多一个）。"""
        for correction in self._corrections():
            if (correction.get("关联批次") == intake_batch
                    and str(correction.get("原始行号")) == str(row_num)
                    and correction.get("status") == "已确认"):
                return {
                    "工单类型": "字段补正",
                    "工单号": correction.get("补正单号"),
                    "确认值": correction.get("补正值"),
                    "时间": correction.get("确认时间") or "",
                }
        for order in self._orders():
            if order.get("关联批次") != intake_batch:
                continue
            for item in order.get("派修明细") or []:
                if (str(item.get("原始行号")) == str(row_num)
                        and item.get("处理状态") == ITEM_CONFIRMED):
                    receipt = item.get("回执") or {}
                    return {
                        "工单类型": "派修",
                        "工单号": order.get("派修单号"),
                        "确认值": item.get("提供值"),
                        "时间": receipt.get("时间") or "",
                    }
        return None

    # ------------------------------------------------------------------
    # 闭合阻塞清单
    # ------------------------------------------------------------------
    def closure_board(self, intake_batch: str) -> tuple[bool, str, dict[str, Any] | None]:
        """服务端核对闭合阻塞清单：真实缺字段、待复核隔离行与已办结结论。"""
        batch = self._batch.find_by_intake(intake_batch)
        if batch is None:
            return False, f"投递批次 {intake_batch} 没有对应批次记录", None

        field_blockers = field_blockers_of(intake_batch)
        pending_fields: list[dict[str, Any]] = []
        for row_num in sorted(
                field_blockers, key=lambda x: int(x) if x.isdigit() else 0):
            fields = field_blockers[row_num]
            confirmed = self._confirmed_of(intake_batch, row_num)
            pending_fields.append({
                "原始行号": row_num,
                "阻塞类型": "缺字段",
                "字段错误": [
                    {
                        "解析编号": f.get("解析编号"),
                        "字段名称": f.get("字段名称"),
                        "原始取值": f.get("原始取值"),
                        "命中模板": f.get("命中模板"),
                    }
                    for f in fields
                ],
                "工单": self._work_orders_of(intake_batch, row_num),
                "接手工单": confirmed.get("工单号") if confirmed else None,
            })

        pending_quarantine: list[dict[str, Any]] = []
        for entry in self._active_quarantine(intake_batch):
            row_num = str(entry.get("原始行号"))
            pending_quarantine.append({
                "原始行号": row_num,
                "阻塞类型": "待复核隔离",
                "隔离编号": entry.get("隔离编号"),
                "失败字段": entry.get("失败字段"),
                "失败原因": entry.get("失败原因"),
                "隔离状态": entry.get("status"),
                "原始行文本": entry.get("原始行文本"),
                "工单": self._work_orders_of(intake_batch, row_num),
                "接手工单": None,
            })

        board = {
            "关联批次": intake_batch,
            "批次记录编号": batch.get("批次记录编号"),
            "批次状态": batch.get("批次状态"),
            "status": batch.get("status"),
            "总行数": batch.get("总行数"),
            "成功行数": batch.get("成功行数"),
            "隔离行数": batch.get("隔离行数"),
            "阻塞行数": len(pending_fields) + len(pending_quarantine),
            "可闭合": not pending_fields and not pending_quarantine,
            "待补字段": pending_fields,
            "待复核隔离": pending_quarantine,
            "已办结": self._resolved_rows(intake_batch),
            "派修单": [
                self._order_view(order) for order in self._orders()
                if order.get("关联批次") == intake_batch
            ],
        }
        return True, "闭合阻塞清单已按真实明细核对", board

    def _resolved_rows(self, intake_batch: str) -> list[dict[str, Any]]:
        """已办结行：补正确认与隔离回补/废弃的结论同步回闭合清单。"""
        resolved: list[dict[str, Any]] = []
        confirmed_rows: set[str] = set()
        for correction in self._corrections():
            if (correction.get("关联批次") == intake_batch
                    and correction.get("status") == "已确认"):
                row_num = str(correction.get("原始行号"))
                confirmed_rows.add(row_num)
                resolved.append({
                    "原始行号": row_num,
                    "阻塞类型": "缺字段",
                    "办结方式": "字段补正",
                    "接手工单": correction.get("补正单号"),
                    "工单类型": "字段补正",
                    "确认值": correction.get("补正值"),
                    "结论": f"字段 {correction.get('字段名称')} 已补正为 {correction.get('补正值')}",
                    "时间": correction.get("确认时间") or "",
                    "工单": self._work_orders_of(intake_batch, row_num),
                })
        for order in self._orders():
            if order.get("关联批次") != intake_batch:
                continue
            for item in order.get("派修明细") or []:
                if (item.get("阻塞类型") == "缺字段"
                        and item.get("处理状态") == ITEM_CONFIRMED):
                    row_num = str(item.get("原始行号"))
                    if row_num in confirmed_rows:
                        continue
                    confirmed_rows.add(row_num)
                    receipt = item.get("回执") or {}
                    resolved.append({
                        "原始行号": row_num,
                        "阻塞类型": "缺字段",
                        "办结方式": "派修补正",
                        "接手工单": order.get("派修单号"),
                        "工单类型": "派修",
                        "确认值": item.get("提供值"),
                        "结论": f"派修提交值 {item.get('提供值')} 已确认回补原行",
                        "时间": receipt.get("时间") or "",
                        "工单": self._work_orders_of(intake_batch, row_num),
                    })
        for entry in store.rows("row_quarantine"):
            if (entry.get("关联批次") != intake_batch
                    or entry.get("status") not in ("已回补", "已废弃")):
                continue
            row_num = str(entry.get("原始行号"))
            resolved.append({
                "原始行号": row_num,
                "阻塞类型": "待复核隔离",
                "办结方式": "隔离回补" if entry.get("status") == "已回补" else "隔离废弃",
                "接手工单": entry.get("隔离编号"),
                "工单类型": "坏行隔离",
                "确认值": "",
                "结论": entry.get("复核结论") or str(entry.get("status")),
                "时间": entry.get("复核时间") or "",
                "工单": self._work_orders_of(intake_batch, row_num),
            })
        resolved.sort(
            key=lambda r: int(r["原始行号"]) if str(r["原始行号"]).isdigit() else 0)
        return resolved

    @staticmethod
    def _order_view(order: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": order.get("id"),
            "派修单号": order.get("派修单号"),
            "关联批次": order.get("关联批次"),
            "派修行范围": order.get("派修行范围"),
            "受理人": order.get("受理人"),
            "派修时间": order.get("派修时间"),
            "办结时间": order.get("办结时间") or "",
            "status": order.get("status"),
            "派修明细": [dict(item) for item in order.get("派修明细") or []],
        }

    # ------------------------------------------------------------------
    # 派修单：从阻塞清单派修，打开时的字段错误与隔离依据留快照
    # ------------------------------------------------------------------
    def create_dispatch(
        self, intake_batch: str, row_nums: list[int], dispatcher: str, now: str
    ) -> tuple[bool, str, dict[str, Any] | None]:
        batch = self._batch.find_by_intake(intake_batch)
        if batch is None:
            return False, f"投递批次 {intake_batch} 没有对应批次记录", None
        if batch.get("status") in ("已闭合", "已作废"):
            return False, f"批次 {intake_batch} 已{batch.get('status')}，无需派修", None
        if not row_nums:
            return False, "派修范围不能为空", None

        ok, _msg, board = self.closure_board(intake_batch)
        assert ok and board is not None
        blocker_map = {
            str(row["原始行号"]): row
            for row in board["待补字段"] + board["待复核隔离"]
        }

        snapshot: list[dict[str, Any]] = []
        items: list[dict[str, Any]] = []
        for num in row_nums:
            key = str(num)
            blocker = blocker_map.get(key)
            if blocker is None:
                return False, f"第 {num} 行当前不是闭合阻塞行，不能派修", None
            if blocker["阻塞类型"] == "待复核隔离":
                # 派给坏行复核的只能是当前仍隔离的原行
                snapshot.append({
                    "原始行号": key,
                    "阻塞类型": "待复核隔离",
                    "字段错误": [],
                    "隔离依据": {
                        "隔离编号": blocker.get("隔离编号"),
                        "失败字段": blocker.get("失败字段"),
                        "失败原因": blocker.get("失败原因"),
                        "隔离状态": blocker.get("隔离状态"),
                    },
                })
                items.append({
                    "原始行号": key,
                    "阻塞类型": "待复核隔离",
                    "处理状态": ITEM_OPEN_QUAR,
                    "隔离编号": blocker.get("隔离编号"),
                    "提供值": "",
                    "回执": None,
                })
            else:
                # 缺字段行走修订值补正，不登记为新的隔离
                snapshot.append({
                    "原始行号": key,
                    "阻塞类型": "缺字段",
                    "字段错误": blocker.get("字段错误") or [],
                    "隔离依据": None,
                })
                items.append({
                    "原始行号": key,
                    "阻塞类型": "缺字段",
                    "处理状态": ITEM_OPEN_FIELD,
                    "提供值": "",
                    "回执": None,
                })

        rows = self._orders()
        seq = sum(1 for order in rows if order.get("关联批次") == intake_batch) + 1
        order_no = f"CD-{intake_batch}-{seq}"
        entry = {
            "id": max((int(o.get("id", 0)) for o in rows), default=0) + 1,
            "status": "已受理",
            "pending": True,
            "abnormal": False,
            "派修单号": order_no,
            "关联批次": intake_batch,
            "派修行范围": ",".join(str(n) for n in row_nums),
            "受理人": dispatcher,
            "派修时间": now,
            "办结时间": "",
            "阻塞快照": snapshot,
            "派修明细": items,
        }
        rows.append(entry)
        return True, (
            f"派修单 {order_no} 已受理，第 {entry['派修行范围']} 行范围已交给坏行隔离"
        ), dict(entry)

    def dispatch_detail(self, order_no: str) -> tuple[bool, str, dict[str, Any] | None]:
        """派修单回查：返回打开时的阻塞快照（不被后来的修复改写）与当前明细。"""
        order = self._find_order(order_no)
        if order is None:
            return False, f"派修单 {order_no} 不存在", None
        detail = self._order_view(order)
        detail["阻塞快照"] = [dict(item) for item in order.get("阻塞快照") or []]
        return True, "派修单回查", detail

    # ------------------------------------------------------------------
    # 修订值仲裁：同一原行只确认一个合法值，回执重放不重复生效
    # ------------------------------------------------------------------
    @staticmethod
    def _legal_value(field_name: str, value: str) -> bool:
        text = str(value or "").strip()
        if not text:
            return False
        lowered = str(field_name or "").lower()
        numeric = any(h in lowered for h in NUMERIC_HINTS) or any(
            h in str(field_name or "") for h in NUMERIC_HINTS_CN)
        if numeric:
            try:
                float(text)
            except ValueError:
                return False
        return True

    def _submit_value(
        self, intake_batch: str, row_num: str, value: str, *,
        source_type: str, source_no: str, now: str,
        field_name: str | None = None,
    ) -> tuple[bool, str, dict[str, Any] | None]:
        """提交修订值并仲裁：已确认的行回执被接手，否则确认并回补字段解析。"""
        receipt = {
            "回执编号": f"RC-{source_no}-{row_num}",
            "工单号": source_no,
            "工单类型": source_type,
            "原始行号": str(row_num),
            "时间": now,
            "重复回执": False,
        }
        confirmed = self._confirmed_of(intake_batch, row_num)
        if confirmed is not None:
            receipt.update({
                "结论": "被接手",
                "确认值": confirmed.get("确认值"),
                "接手工单": confirmed.get("工单号"),
            })
            return True, (
                f"第 {row_num} 行已由工单 {confirmed.get('工单号')} "
                f"确认值 {confirmed.get('确认值')}，本单被接手"
            ), receipt

        failed = self._failed_parse_rows(intake_batch, row_num)
        if not failed:
            return False, f"批次 {intake_batch} 第 {row_num} 行没有待补字段，不能提交修订值", None
        targets = failed
        if field_name:
            targets = [f for f in failed if f.get("字段名称") == field_name]
            if not targets:
                return False, f"字段 {field_name} 不是第 {row_num} 行的待补字段", None
        elif len({str(f.get("字段名称")) for f in failed}) > 1:
            return False, f"第 {row_num} 行有多个待补字段，请指定字段名称", None

        field_label = str(targets[0].get("字段名称"))
        if not self._legal_value(field_label, value):
            return False, f"提交值「{value}」不是字段 {field_label} 的合法修订值", None

        for target in targets:
            target["解析取值"] = value
            target["status"] = "解析成功"
            target["pending"] = False
            target["abnormal"] = False
            target["补正来源"] = source_no
            target["补正时间"] = now
        # 字段解析的实际补正参与关批：按真实明细刷新批次计数
        self._batch.refresh_batch_counts(intake_batch)

        receipt.update({"结论": "已确认", "确认值": value, "接手工单": source_no})
        return True, f"第 {row_num} 行字段 {field_label} 已确认修订值 {value}", receipt

    def submit_correction_value(
        self, order_no: str, value: str, now: str
    ) -> tuple[bool, str, dict[str, Any] | None]:
        correction = self._find_correction(order_no)
        if correction is None:
            return False, f"补正单 {order_no} 不存在", None
        existing = correction.get("回执")
        if existing:
            replay = dict(existing)
            replay["重复回执"] = True
            return True, (
                f"补正单 {order_no} 回执重放，结论 {existing.get('结论')}，不重复应用"
            ), replay
        ok, msg, receipt = self._submit_value(
            str(correction.get("关联批次")), str(correction.get("原始行号")), value,
            source_type="字段补正", source_no=order_no, now=now,
            field_name=str(correction.get("字段名称") or "") or None)
        if receipt is None:
            return False, msg, None
        correction["补正值"] = value
        correction["回执"] = receipt
        if receipt.get("结论") == "已确认":
            correction["status"] = "已确认"
            correction["确认时间"] = now
        else:
            correction["status"] = "被接手"
        correction["pending"] = False
        return True, msg, receipt

    def submit_dispatch_value(
        self, order_no: str, row_num: str, value: str, now: str
    ) -> tuple[bool, str, dict[str, Any] | None]:
        order = self._find_order(order_no)
        if order is None:
            return False, f"派修单 {order_no} 不存在", None
        if order.get("status") == "已作废":
            return False, f"派修单 {order_no} 已作废，不能提交修订值", None
        item = next(
            (i for i in order.get("派修明细") or []
             if str(i.get("原始行号")) == str(row_num)), None)
        if item is None:
            return False, f"派修单 {order_no} 不包含第 {row_num} 行", None
        if item.get("阻塞类型") != "缺字段":
            return False, f"第 {row_num} 行是隔离行，请走领办回补而不是提交修订值", None
        existing = item.get("回执")
        if existing:
            replay = dict(existing)
            replay["重复回执"] = True
            return True, (
                f"派修单 {order_no} 第 {row_num} 行回执重放，"
                f"结论 {existing.get('结论')}，不重复应用"
            ), replay
        ok, msg, receipt = self._submit_value(
            str(order.get("关联批次")), str(row_num), value,
            source_type="派修", source_no=order_no, now=now)
        if receipt is None:
            return False, msg, None
        item["提供值"] = value
        item["回执"] = receipt
        item["处理状态"] = (
            ITEM_CONFIRMED if receipt.get("结论") == "已确认" else ITEM_TAKEN_OVER)
        self._maybe_finish(order, now)
        return True, msg, receipt

    # ------------------------------------------------------------------
    # 字段补正单：另一路工单，登记时服务端核对真实缺字段
    # ------------------------------------------------------------------
    def create_correction(
        self, intake_batch: str, row_num: str, field_name: str,
        submitter: str, value: str | None, now: str,
    ) -> tuple[bool, str, dict[str, Any] | None]:
        batch = self._batch.find_by_intake(intake_batch)
        if batch is None:
            return False, f"投递批次 {intake_batch} 没有对应批次记录", None
        failed = self._failed_parse_rows(intake_batch, row_num)
        if not failed:
            return False, (
                f"批次 {intake_batch} 第 {row_num} 行没有真实缺字段，不能登记补正单"
            ), None
        names = {str(f.get("字段名称")) for f in failed}
        if field_name not in names:
            return False, (
                f"字段 {field_name} 不在第 {row_num} 行待补字段 {sorted(names)} 中"
            ), None
        for correction in self._corrections():
            if (correction.get("关联批次") == intake_batch
                    and str(correction.get("原始行号")) == str(row_num)
                    and correction.get("字段名称") == field_name
                    and correction.get("status") == "待确认"):
                return False, (
                    f"第 {row_num} 行字段 {field_name} 已有待确认补正单 "
                    f"{correction.get('补正单号')}"
                ), None

        rows = self._corrections()
        order_no = f"FC-{intake_batch}-{row_num}-{len(rows) + 1}"
        entry = {
            "id": max((int(c.get("id", 0)) for c in rows), default=0) + 1,
            "status": "待确认",
            "pending": True,
            "abnormal": False,
            "补正单号": order_no,
            "关联批次": intake_batch,
            "原始行号": str(row_num),
            "字段名称": field_name,
            "补正值": "",
            "提交人": submitter,
            "登记时间": now,
            "确认时间": "",
        }
        rows.append(entry)
        if value is not None and str(value).strip():
            ok, msg, _receipt = self.submit_correction_value(order_no, value, now)
            return ok, msg, dict(self._find_correction(order_no) or entry)
        return True, f"补正单 {order_no} 已登记，待提交补正值", dict(entry)

    # ------------------------------------------------------------------
    # 坏行隔离：从阻塞清单领办当前仍隔离的原行并回补
    # ------------------------------------------------------------------
    def _quarantine_of_row(
        self, intake_batch: str, row_num: str
    ) -> dict[str, Any] | None:
        for entry in store.rows("row_quarantine"):
            if (entry.get("关联批次") == intake_batch
                    and str(entry.get("原始行号")) == str(row_num)):
                return entry
        return None

    def claim_isolation(
        self, intake_batch: str, row_num: str, reviewer: str
    ) -> tuple[bool, str, dict[str, Any] | None]:
        """领办隔离复核：只有当前仍隔离的原行可以领办，缺字段不算隔离。"""
        target = self._quarantine_of_row(intake_batch, row_num)
        if target is None:
            return False, (
                f"批次 {intake_batch} 第 {row_num} 行没有隔离登记，缺字段请走字段补正"
            ), None
        if target.get("status") not in ("已隔离", "复核中"):
            return False, (
                f"第 {row_num} 行隔离状态为 {target.get('status')}，"
                f"只有当前仍隔离的原行才能领办复核"
            ), None
        if target.get("status") == "已隔离":
            ok, msg = self._quarantine.submit_review(
                str(target.get("隔离编号")), reviewer)
            if not ok:
                return False, msg, None
        for order in self._orders():
            if order.get("关联批次") != intake_batch or order.get("status") == "已作废":
                continue
            for item in order.get("派修明细") or []:
                if (str(item.get("原始行号")) == str(row_num)
                        and item.get("阻塞类型") == "待复核隔离"
                        and item.get("处理状态") == ITEM_OPEN_QUAR):
                    item["处理状态"] = ITEM_CLAIMED
        return True, f"第 {row_num} 行隔离已由 {reviewer} 领办，进入复核", dict(target)

    def reinstate_isolation(
        self, intake_batch: str, row_num: str, reviewer: str,
        conclusion: str, now: str,
    ) -> tuple[bool, str, dict[str, Any] | None]:
        """隔离回补：复核结论同步到闭合清单，批次与隔离行仍可分别核对。"""
        target = self._quarantine_of_row(intake_batch, row_num)
        if target is None:
            return False, f"批次 {intake_batch} 第 {row_num} 行没有隔离登记", None
        if target.get("status") not in ("已隔离", "复核中"):
            return False, (
                f"第 {row_num} 行隔离状态为 {target.get('status')}，不能回补"
            ), dict(target)
        ok, msg, row = self._quarantine.reinstate_to_batch(
            str(target.get("隔离编号")), reviewer, conclusion, now)
        if not ok:
            return False, msg, row

        for order in self._orders():
            if order.get("关联批次") != intake_batch or order.get("status") == "已作废":
                continue
            for item in order.get("派修明细") or []:
                if (str(item.get("原始行号")) == str(row_num)
                        and item.get("阻塞类型") == "待复核隔离"
                        and item.get("处理状态") in (ITEM_OPEN_QUAR, ITEM_CLAIMED)):
                    item["处理状态"] = ITEM_REINSTATED
                    item["回执"] = {
                        "回执编号": f"RC-{order.get('派修单号')}-{row_num}",
                        "工单号": order.get("派修单号"),
                        "工单类型": "派修",
                        "原始行号": str(row_num),
                        "结论": "已回补",
                        "确认值": "",
                        "接手工单": target.get("隔离编号"),
                        "时间": now,
                        "重复回执": False,
                    }
            self._maybe_finish(order, now)
        self._reopen_if_still_blocked(intake_batch)
        return True, msg, row

    def _reopen_if_still_blocked(self, intake_batch: str) -> None:
        """回补后仍有缺字段阻塞时，批次不得保持已闭合。"""
        batch = self._batch.find_by_intake(intake_batch)
        if batch is None or batch.get("status") != "已闭合":
            return
        if field_blockers_of(intake_batch) or self._active_quarantine(intake_batch):
            batch["批次状态"] = "存在隔离"
            batch["status"] = "存在隔离"
            batch["pending"] = True
            batch["abnormal"] = True
            batch["完成时间"] = ""

    # ------------------------------------------------------------------
    # 批次闭合与派修单动作
    # ------------------------------------------------------------------
    def close_batch(
        self, intake_batch: str, now: str
    ) -> tuple[bool, str, dict[str, Any] | None]:
        """按实际回补结果继续闭合批次（阻塞清单清空后才允许闭合）。"""
        return self._batch.close_batch(intake_batch, now)

    @staticmethod
    def _maybe_finish(order: dict[str, Any], now: str) -> None:
        items = order.get("派修明细") or []
        if items and all(i.get("处理状态") in ITEM_DONE_STATES for i in items):
            order["status"] = "已办结"
            order["pending"] = False
            order["办结时间"] = now

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if action == "办结派修":
            if entry.get("status") == "已办结":
                return None, f"派修单 {entry.get('派修单号')} 已办结"
            if entry.get("status") == "已作废":
                return None, f"派修单 {entry.get('派修单号')} 已作废，不能办结"
            items = entry.get("派修明细") or []
            unresolved = [
                i for i in items if i.get("处理状态") not in ITEM_DONE_STATES]
            if unresolved:
                rows = "、".join(str(i.get("原始行号")) for i in unresolved)
                return None, (
                    f"派修单 {entry.get('派修单号')} 第 {rows} 行仍未办结，不能办结"
                )
            entry["status"] = "已办结"
            entry["pending"] = False
            return entry, f"派修单 {entry.get('派修单号')} 已办结"
        if action == "作废派修":
            if entry.get("status") == "已办结":
                return None, f"派修单 {entry.get('派修单号')} 已办结，不能作废"
            if entry.get("status") == "已作废":
                return None, f"派修单 {entry.get('派修单号')} 已作废"
            entry["status"] = "已作废"
            entry["pending"] = False
            entry["abnormal"] = True
            return entry, f"派修单 {entry.get('派修单号')} 已作废"
        return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
