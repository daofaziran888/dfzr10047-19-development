"""闭合阻塞派修链路测试：缺字段与待复核隔离分开派修，并发补正只确认一个值。

场景锚点：seed 批次 FI-20260903001（PB-006，存在隔离）
- 第 6 行 amount 缺金额（field_parse 部分失败，无隔离登记）
- 第 8 行 rec_timestamp 日期格式错误（RQ-FI-20260903001-8 已隔离）
- FC-FI-20260903001-6-1：另一班为第 6 行登记的补正单，待确认
"""
from __future__ import annotations

import pytest

from app.routers import closure as closure_router
from app.services import SERVICES
from app.store import store

BATCH = "FI-20260903001"
QUAR_NO = "RQ-FI-20260903001-8"
CORRECTION_NO = "FC-FI-20260903001-6-1"
NOW = "2026-09-03T10:00:00"


@pytest.fixture()
def fresh_store():
    store.reload_seed()
    yield store
    store.reload_seed()


@pytest.fixture()
def svc():
    return SERVICES["closure_dispatch"]


def _parse_row(batch: str, line: str) -> dict:
    return next(
        r for r in store.rows("field_parse")
        if r["关联批次"] == batch and r["解析行号"] == line)


def _batch_row(batch: str) -> dict:
    return next(
        r for r in store.rows("parse_batch") if r["关联投递批次"] == batch)


def _make_dispatch(svc, rows=(6, 8)) -> str:
    ok, msg, order = svc.create_dispatch(BATCH, list(rows), "值班员-老陈", NOW)
    assert ok, msg
    return order["派修单号"]


class TestClosureBoard:
    def test_board_separates_missing_field_and_quarantine(self, fresh_store, svc):
        ok, _msg, board = svc.closure_board(BATCH)
        assert ok is True
        assert [r["原始行号"] for r in board["待补字段"]] == ["6"]
        assert [r["原始行号"] for r in board["待复核隔离"]] == ["8"]
        row6 = board["待补字段"][0]
        assert row6["字段错误"][0]["字段名称"] == "amount"
        assert row6["工单"][0]["工单号"] == CORRECTION_NO  # 另一班已登记未确认
        row8 = board["待复核隔离"][0]
        assert row8["隔离编号"] == QUAR_NO
        assert board["阻塞行数"] == 2
        assert board["可闭合"] is False

    def test_missing_field_not_counted_as_unreviewed_quarantine(
            self, fresh_store, svc):
        _make_dispatch(svc)
        quarantine = SERVICES["row_quarantine"]
        # 派修后缺字段行不产生新的隔离登记，未复核隔离仍只有第 8 行
        entries = [r for r in store.rows("row_quarantine") if r["关联批次"] == BATCH]
        assert len(entries) == 1
        unreviewed = quarantine.unreviewed_rows(BATCH)
        assert [r["原始行号"] for r in unreviewed] == ["8"]


class TestDispatch:
    def test_dispatch_covers_both_rows_with_snapshot(self, fresh_store, svc):
        order_no = _make_dispatch(svc)
        ok, _msg, detail = svc.dispatch_detail(order_no)
        assert ok is True
        assert detail["status"] == "已受理"
        snapshot = {s["原始行号"]: s for s in detail["阻塞快照"]}
        assert snapshot["6"]["阻塞类型"] == "缺字段"
        assert snapshot["6"]["字段错误"][0]["字段名称"] == "amount"
        assert snapshot["8"]["阻塞类型"] == "待复核隔离"
        assert snapshot["8"]["隔离依据"]["隔离编号"] == QUAR_NO
        items = {i["原始行号"]: i for i in detail["派修明细"]}
        assert items["6"]["处理状态"] == "待提交"
        assert items["8"]["处理状态"] == "待领办"

    def test_dispatch_rejects_non_blocker_row(self, fresh_store, svc):
        ok, msg, order = svc.create_dispatch(BATCH, [5], "值班员", NOW)
        assert ok is False
        assert "不是闭合阻塞行" in msg
        assert order is None

    def test_dispatch_rejects_closed_batch(self, fresh_store, svc):
        ok, msg, _ = svc.create_dispatch("FI-20260901001", [5], "值班员", NOW)
        assert ok is False
        assert "无需派修" in msg

    def test_snapshot_not_rewritten_by_later_fix(self, fresh_store, svc):
        order_no = _make_dispatch(svc)
        svc.submit_correction_value(CORRECTION_NO, "125", NOW)
        # 字段解析已被实际补正
        assert _parse_row(BATCH, "6")["status"] == "解析成功"
        ok, _msg, detail = svc.dispatch_detail(order_no)
        snap6 = next(s for s in detail["阻塞快照"] if s["原始行号"] == "6")
        # 后来的修复不改写打开时的字段错误
        assert snap6["字段错误"][0]["原始取值"] == ""
        assert snap6["字段错误"][0]["字段名称"] == "amount"


class TestConcurrentValueArbitration:
    def test_correction_125_wins_over_dispatch_120(self, fresh_store, svc):
        order_no = _make_dispatch(svc)
        ok, msg, receipt = svc.submit_correction_value(CORRECTION_NO, "125", NOW)
        assert ok is True
        assert receipt["结论"] == "已确认"
        assert receipt["确认值"] == "125"
        ok, msg, receipt = svc.submit_dispatch_value(order_no, "6", "120", NOW)
        assert ok is True
        assert receipt["结论"] == "被接手"
        assert receipt["确认值"] == "125"
        assert receipt["接手工单"] == CORRECTION_NO
        # 第 6 行只确认一个值
        row6 = _parse_row(BATCH, "6")
        assert row6["解析取值"] == "125"
        assert row6["补正来源"] == CORRECTION_NO
        confirmed = svc._confirmed_of(BATCH, "6")
        assert confirmed["工单号"] == CORRECTION_NO
        # 被接手的派修单保留提交值，可回查
        ok, _msg, detail = svc.dispatch_detail(order_no)
        item6 = next(i for i in detail["派修明细"] if i["原始行号"] == "6")
        assert item6["处理状态"] == "被接手"
        assert item6["提供值"] == "120"

    def test_dispatch_120_wins_when_submitted_first(self, fresh_store, svc):
        order_no = _make_dispatch(svc)
        ok, _msg, receipt = svc.submit_dispatch_value(order_no, "6", "120", NOW)
        assert receipt["结论"] == "已确认"
        ok, _msg, receipt = svc.submit_correction_value(CORRECTION_NO, "125", NOW)
        assert receipt["结论"] == "被接手"
        assert receipt["接手工单"] == order_no
        assert _parse_row(BATCH, "6")["解析取值"] == "120"
        correction = svc._find_correction(CORRECTION_NO)
        assert correction["status"] == "被接手"
        assert correction["补正值"] == "125"  # 保留其他选择

    def test_replayed_receipt_counts_once(self, fresh_store, svc):
        _make_dispatch(svc)
        ok, _msg, receipt = svc.submit_correction_value(CORRECTION_NO, "125", NOW)
        assert receipt["结论"] == "已确认"
        success_after = _batch_row(BATCH)["成功行数"]
        ok, msg, replay = svc.submit_correction_value(CORRECTION_NO, "125", NOW)
        assert ok is True
        assert replay["重复回执"] is True
        assert replay["结论"] == "已确认"
        assert "不重复应用" in msg
        # 批次计数不因重放二次增加
        assert _batch_row(BATCH)["成功行数"] == success_after
        confirmed = [
            r for r in store.rows("field_parse")
            if r["关联批次"] == BATCH and r["解析行号"] == "6"
            and r.get("补正来源")]
        assert len(confirmed) == 1

    def test_illegal_value_rejected_without_receipt(self, fresh_store, svc):
        ok, msg, receipt = svc.submit_correction_value(CORRECTION_NO, "abc", NOW)
        assert ok is False
        assert "合法修订值" in msg
        assert receipt is None
        correction = svc._find_correction(CORRECTION_NO)
        assert correction["status"] == "待确认"
        assert correction["补正值"] == ""

    def test_correction_requires_real_missing_field(self, fresh_store, svc):
        ok, msg, _ = svc.create_correction(BATCH, "5", "amount", "另一班", None, NOW)
        assert ok is False
        assert "没有真实缺字段" in msg
        ok, msg, _ = svc.create_correction(BATCH, "6", "rec_id", "另一班", None, NOW)
        assert ok is False
        assert "待补字段" in msg
        # 同一行同一字段已有待确认补正单时不得重复登记
        ok, msg, _ = svc.create_correction(BATCH, "6", "amount", "另一班", None, NOW)
        assert ok is False
        assert "已有待确认补正单" in msg

    def test_resolved_row_keeps_other_options_and_evidence(self, fresh_store, svc):
        order_no = _make_dispatch(svc)
        svc.submit_correction_value(CORRECTION_NO, "125", NOW)
        svc.submit_dispatch_value(order_no, "6", "120", NOW)
        ok, _msg, board = svc.closure_board(BATCH)
        assert board["待补字段"] == []
        resolved6 = next(r for r in board["已办结"] if r["原始行号"] == "6")
        assert resolved6["接手工单"] == CORRECTION_NO
        assert resolved6["确认值"] == "125"
        # 其他工单选择保留可见，含被接手的派修值 120
        offers = {(w["工单号"], w["提交值"]) for w in resolved6["工单"]}
        assert (CORRECTION_NO, "125") in offers
        assert (order_no, "120") in offers


class TestIsolationClaimAndReinstate:
    def test_only_isolated_rows_can_be_claimed(self, fresh_store, svc):
        _make_dispatch(svc)
        ok, msg, _ = svc.claim_isolation(BATCH, "6", "复核员")
        assert ok is False
        assert "没有隔离登记" in msg

    def test_claim_and_reinstate_syncs_board(self, fresh_store, svc):
        order_no = _make_dispatch(svc)
        ok, msg, _ = svc.claim_isolation(BATCH, "8", "复核员-小赵")
        assert ok is True
        quar = next(r for r in store.rows("row_quarantine") if r["隔离编号"] == QUAR_NO)
        assert quar["status"] == "复核中"
        detail = svc.dispatch_detail(order_no)[2]
        item8 = next(i for i in detail["派修明细"] if i["原始行号"] == "8")
        assert item8["处理状态"] == "已领办"

        ok, msg, row = svc.reinstate_isolation(
            BATCH, "8", "复核员-小赵", "人工修正为2026-09-03 08:10:00", NOW)
        assert ok is True
        assert quar["status"] == "已回补"
        detail = svc.dispatch_detail(order_no)[2]
        item8 = next(i for i in detail["派修明细"] if i["原始行号"] == "8")
        assert item8["处理状态"] == "已回补"
        assert item8["回执"]["结论"] == "已回补"
        # 回补结论同步到闭合清单，隔离行可单独核对
        board = svc.closure_board(BATCH)[2]
        resolved8 = next(r for r in board["已办结"] if r["原始行号"] == "8")
        assert resolved8["办结方式"] == "隔离回补"
        assert resolved8["接手工单"] == QUAR_NO
        # 已回补的行不能再领办
        ok, msg, _ = svc.claim_isolation(BATCH, "8", "复核员")
        assert ok is False
        assert "仍隔离" in msg


class TestCloseBatch:
    def test_close_blocked_until_all_blockers_resolved(self, fresh_store, svc):
        ok, msg, _ = svc.close_batch(BATCH, NOW)
        assert ok is False
        assert "未复核" in msg
        # 先回补第 8 行：缺字段仍在，批次不得保持闭合
        svc.claim_isolation(BATCH, "8", "复核员")
        svc.reinstate_isolation(BATCH, "8", "复核员", "人工修正", NOW)
        assert _batch_row(BATCH)["status"] == "存在隔离"
        ok, msg, _ = svc.close_batch(BATCH, NOW)
        assert ok is False
        assert "缺字段" in msg
        # 补正第 6 行后按实际回补继续闭合
        svc.submit_correction_value(CORRECTION_NO, "125", NOW)
        ok, msg, batch = svc.close_batch(BATCH, NOW)
        assert ok is True
        assert batch["批次状态"] == "已闭合"
        assert _batch_row(BATCH)["成功行数"] == "8"
        assert _batch_row(BATCH)["隔离行数"] == "0"

    def test_confirmed_correction_participates_in_counts(self, fresh_store, svc):
        before = _batch_row(BATCH)["成功行数"]
        svc.submit_correction_value(CORRECTION_NO, "125", NOW)
        assert _batch_row(BATCH)["成功行数"] == str(int(before) + 1)


class TestRouterScenario:
    def test_full_story_through_router(self, fresh_store):
        """派修第 6/8 行；另一路提交 125、派修端提交 120；回执后开坏行处理。"""
        # 值班员发起派修：缺金额的第 6 行 + 待隔离的第 8 行
        result = closure_router.create_dispatch(
            closure_router.DispatchPayload(
                batch=BATCH, rows=[6, 8], dispatcher="值班员-老陈"))
        assert result.ok is True
        order_no = result.entry["派修单号"]

        # 并发：另一路给第 6 行提交 125，派修端提供 120
        r1 = closure_router.submit_correction_value(
            CORRECTION_NO, closure_router.CorrectionValuePayload(value="125"))
        r2 = closure_router.submit_dispatch_value(
            order_no, closure_router.DispatchValuePayload(row=6, value="120"))
        assert r1.entry["回执"]["结论"] == "已确认"
        assert r2.entry["回执"]["结论"] == "被接手"

        # 回执出来后打开坏行处理：第 6 行已办结，第 8 行仍待复核
        board = closure_router.closure_blockers(batch=BATCH)
        assert board["待补字段"] == []
        assert [r["原始行号"] for r in board["待复核隔离"]] == ["8"]
        resolved6 = next(r for r in board["已办结"] if r["原始行号"] == "6")
        assert resolved6["确认值"] == "125"

        # 第 6 行只确认一个值：字段解析里只有 125，没有 120
        row6_values = {
            r["解析取值"] for r in store.rows("field_parse")
            if r["关联批次"] == BATCH and r["解析行号"] == "6"}
        assert row6_values == {"125"}

        # 第 8 行独立领办回补
        claim = closure_router.claim_isolation(
            closure_router.ClaimPayload(batch=BATCH, row=8, reviewer="复核员-小赵"))
        assert claim.ok is True
        reinstated = closure_router.reinstate_isolation(
            closure_router.ReinstatePayload(
                batch=BATCH, row=8, reviewer="复核员-小赵",
                conclusion="人工修正为2026-09-03 08:10:00"))
        assert reinstated.ok is True

        # 阻塞清空，批次闭合；原批次与隔离行仍可分别核对
        board = closure_router.closure_blockers(batch=BATCH)
        assert board["阻塞行数"] == 0
        assert board["可闭合"] is True
        assert _batch_row(BATCH)["status"] == "已闭合"
        quar = next(r for r in store.rows("row_quarantine") if r["隔离编号"] == QUAR_NO)
        assert quar["status"] == "已回补"
        assert "人工修正" in quar["复核结论"]

        # 派修单回查：打开时的字段错误与隔离依据仍在
        detail = closure_router.dispatch_detail(order_no)
        snapshot = {s["原始行号"]: s for s in detail["阻塞快照"]}
        assert snapshot["6"]["字段错误"][0]["字段名称"] == "amount"
        assert snapshot["8"]["隔离依据"]["隔离编号"] == QUAR_NO
        assert detail["status"] == "已办结"
