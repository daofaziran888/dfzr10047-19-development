"""字段补正领域服务：登记缺字段原行的补正工单并留存确认轨迹，产出补正单数据集。

补正单与派修单是竞争同一原行的两类工单：创建与提交由闭合派修服务
核对仲裁（同一原行只确认一个合法修订值），本服务承载清单查询与状态骨架。
"""
from __future__ import annotations

from app.services.base import BaseModuleService


class FieldCorrectionService(BaseModuleService):
    MODULE = "field_correction"
    ENTITY = "补正单"
    OPERATION_TERM = "补正"
    LIST_FIELDS = ["补正单号", "关联批次", "原始行号", "字段名称", "补正值", "提交人", "登记时间", "确认时间"]
    REQUIRED_FIELDS = ["补正单号", "关联批次", "原始行号", "字段名称"]
    STATUS_ORDER = ["待确认", "已确认", "被接手"]
    ACTION_RULES: dict[str, str] = {}
    NEGATIVE_ACTIONS: list[str] = []
