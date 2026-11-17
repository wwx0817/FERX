"""
FERX P3 Web 独立 Mock API 服务 (Mock Backend Server)
提供真实 HTTP/REST 接口供前端调用，纯内存维护业务状态，零外部物理依赖。
遵守 P1 隔离规则：不接触真实生产数据库，不修改 P1 任何核心代码。
"""

import hashlib
import json
import os
import time
from typing import Dict, Any, List, Optional
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

app = FastAPI(
    title="FERX Web Console Mock API",
    description="FERX P3 前端专属 Mock 接口服务 (支持真实 HTTP 交互与状态变更)",
    version="1.0.0"
)

# 允许跨域请求
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# =====================================================================
# 1. 内存运行时数据存储 (In-Memory Database)
# =====================================================================

CURRENT_USER = {
    "userId": "usr-lead-zhang",
    "name": "张文华 (总工)",
    "role": "CHIEF_ENGINEER",
    "department": "工艺工程部 & 制造运营中心",
    "tenantId": "tenant-precision-mfg-01",
    "enterpriseName": "华东精密智造装备有限公司",
    "avatar": "ZW",
    "permissions": ["ROLE_CHIEF_ENGINEER", "L0_READ", "L1_WRITE", "L2_APPROVE"]
}

METRICS = {
    "totalMachines": 24,
    "activeMachines": 21,
    "warningMachines": 2,
    "stoppedMachines": 1,
    "overallOEE": 87.4,
    "todayWorkOrdersTotal": 142,
    "todayWorkOrdersCompleted": 98,
    "pendingApprovalsCount": 2,
    "criticalAlertsCount": 1
}

TASKS = [
    {
        "taskId": "TASK-20261107-001",
        "title": "CNC-04 轴温过高停机异常与排产重调度",
        "state": "RUNNING",
        "priority": "HIGH",
        "initiator": "usr-dispatch-li",
        "initiatorName": "李强 (调度员)",
        "createdAt": "10:15:20",
        "currentStep": "正在评估 CNC-06 备选机台工装兼容性与排程",
        "progressPercent": 65,
        "tokenConsumed": 4250,
        "costCny": 0.0085,
        "version": 1,
        "steps": [
            {"name": "捕获 F 模块温度超限告警 (88.5°C / 阈值 80.0°C)", "status": "COMPLETED"},
            {"name": "检索 A 模块工艺路线与机台可用清单", "status": "COMPLETED"},
            {"name": "调用 K 模块排产启发式算法计算最小延期", "status": "IN_PROGRESS"},
            {"name": "生成排产变更建议并提交审批", "status": "PENDING"}
        ]
    },
    {
        "taskId": "TASK-20261107-002",
        "title": "自动焊接机器人 Model-B 紧急换线工艺参数下发",
        "state": "PENDING_APPROVAL",
        "priority": "CRITICAL",
        "initiator": "usr-tech-chen",
        "initiatorName": "陈明 (工艺师)",
        "createdAt": "10:02:11",
        "currentStep": "等待总工程师与质检总监双人审批签名",
        "progressPercent": 40,
        "tokenConsumed": 3120,
        "costCny": 0.0062,
        "version": 1,
        "steps": [
            {"name": "比对 G 模块 V1.4 与 V2.0 配方差异", "status": "COMPLETED"},
            {"name": "生成受控出站意图 (L2 高危动作)", "status": "COMPLETED"},
            {"name": "向 C 模块登记审批工单 APPR-RECIPE-88", "status": "WAITING_APPROVAL"},
            {"name": "持有 claim_proof 写入 PLC 寄存器", "status": "PENDING"}
        ]
    },
    {
        "taskId": "TASK-20261107-004",
        "title": "注塑机油路比例阀压力传感器周期性骤降诊断",
        "state": "TAKEOVER_REQUIRED",
        "priority": "CRITICAL",
        "initiator": "system-auto-monitor",
        "initiatorName": "系统监控守护进程",
        "createdAt": "11:20:45",
        "currentStep": "工具调用连续 3 次返回零值，触发人工接管保护",
        "progressPercent": 50,
        "tokenConsumed": 2100,
        "costCny": 0.0042,
        "version": 1,
        "steps": [
            {"name": "Modbus 4001 寄存器数据采集", "status": "FAILED"},
            {"name": "连续重试无响应，触发接管", "status": "FAILED"}
        ]
    },
    {
        "taskId": "TASK-20261107-005",
        "title": "核心芯片 SC-9002 供应商延期断料调拨预警",
        "state": "PAUSED",
        "priority": "HIGH",
        "initiator": "usr-sc-sun",
        "initiatorName": "孙悦 (采购专员)",
        "createdAt": "09:45:10",
        "currentStep": "已安全暂停：等待采购总监与供应商商务谈判更新",
        "progressPercent": 30,
        "tokenConsumed": 1800,
        "costCny": 0.0036,
        "version": 2,
        "steps": [
            {"name": "计算在途与安全库存耗尽临界日", "status": "COMPLETED"},
            {"name": "用户点击暂停并保存上下文快照", "status": "COMPLETED"}
        ]
    }
]

PENDING_APPROVALS = [
    {
        "approvalId": "APPR-RECIPE-20261107-88",
        "taskId": "TASK-20261107-002",
        "title": "自动焊接机器人 Model-B 紧急换线工艺参数下发",
        "riskLevel": "LEVEL_3_HIGH_RISK",
        "targetDevice": "WELDING_ROBOT_02 (车间B区2号机)",
        "initiator": "陈明 (工艺师)",
        "diffs": [
            {"key": "welding_current", "label": "焊接主电流", "oldVal": "180 A", "newVal": "220 A", "critical": True},
            {"key": "wire_feed_speed", "label": "送丝速度", "oldVal": "4.5 m/min", "newVal": "6.2 m/min", "critical": True},
            {"key": "gas_flow_rate", "label": "保护气流量", "oldVal": "12.0 L/min", "newVal": "15.0 L/min", "critical": False},
            {"key": "torch_angle", "label": "焊枪主倾角", "oldVal": "45.0 deg", "newVal": "42.5 deg", "critical": False}
        ]
    }
]

AUDIT_LOGS = [
    {
        "id": "AUD-9921",
        "timestamp": "2026-11-07 10:15:30",
        "tenantId": "tenant-precision-mfg-01",
        "operator": "赵敏 (ROLE_QA_DIRECTOR)",
        "action": "APPROVE_TICKET_SIGN",
        "target": "APPR-RECIPE-20261107-88",
        "hash": "462983f62bc55a602d94e8d09497712c3115f45b8d4694dae4a8575a95cce924"
    },
    {
        "id": "AUD-9920",
        "timestamp": "2026-11-07 10:02:11",
        "tenantId": "tenant-precision-mfg-01",
        "operator": "陈明 (工艺师)",
        "action": "CREATE_APPROVAL_REQUEST",
        "target": "RECIPE-WELD-B-V2.0",
        "hash": "8e30f514b139488bcaefe21b9ba070f2c9fc9f817ef6d3608627d3e82dde14b4"
    },
    {
        "id": "AUD-9919",
        "timestamp": "2026-11-07 09:15:20",
        "tenantId": "tenant-precision-mfg-01",
        "operator": "李强 (调度员)",
        "action": "DISPATCH_TASK_CREATE",
        "target": "TASK-20261107-001",
        "hash": "5103af9facae6a837174d15e9d7264230d2ed3ea521388e5e0e16ac177029a98"
    }
]

CONNECTORS = [
    {"id": "CONN-MODBUS-01", "name": "车间 A 区注塑机群 Modbus 网关", "protocol": "MODBUS_TCP", "endpoint": "192.168.10.24:502", "status": "ONLINE", "ping": "12ms"},
    {"id": "CONN-CNC-04", "name": "高精度 CNC-04 主轴遥测连接器", "protocol": "OPC_UA", "endpoint": "opc.tcp://192.168.10.55:4840", "status": "WARNING", "ping": "85ms"},
    {"id": "CONN-WELD-02", "name": "自动焊接机器人 02 现场总线", "protocol": "ETHERNET_IP", "endpoint": "192.168.20.12:44818", "status": "STANDBY", "ping": "5ms"}
]

# =====================================================================
# 2. 请求载荷结构 (Schemas)
# =====================================================================

class CreateTaskRequest(BaseModel):
    title: str
    strategy: Optional[str] = "MIN_TARDINESS"

class ResumeTaskRequest(BaseModel):
    expectedVersion: int

class TakeoverRequest(BaseModel):
    fixNotes: str

class SignApprovalRequest(BaseModel):
    pinCode: Optional[str] = "123456"
    agreed: bool = True

class RejectApprovalRequest(BaseModel):
    reason: str


# =====================================================================
# 3. 核心业务 REST API
# =====================================================================

@app.get("/api/v1/user/profile")
def get_user_profile():
    return {"code": 0, "data": CURRENT_USER}

@app.get("/api/v1/metrics/shopfloor")
def get_shopfloor_metrics():
    # 动态同步待审批数量
    METRICS["pendingApprovalsCount"] = len(PENDING_APPROVALS)
    return {"code": 0, "data": METRICS}

@app.get("/api/v1/tasks")
def list_tasks():
    return {"code": 0, "data": TASKS}

@app.post("/api/v1/tasks")
def create_task(req: CreateTaskRequest):
    new_task_id = f"TASK-20261107-00{len(TASKS) + 1}"
    task = {
        "taskId": new_task_id,
        "title": req.title,
        "state": "RUNNING",
        "priority": "HIGH",
        "initiator": CURRENT_USER["userId"],
        "initiatorName": CURRENT_USER["name"],
        "createdAt": time.strftime("%H:%M:%S"),
        "currentStep": f"排产求解器已激活 [{req.strategy}]，正在进行约束分析",
        "progressPercent": 15,
        "tokenConsumed": 1200,
        "costCny": 0.0024,
        "version": 1,
        "steps": [
            {"name": "读取最新排产计划与设备负荷表", "status": "COMPLETED"},
            {"name": "启发式求解多目标最优解", "status": "IN_PROGRESS"}
        ]
    }
    TASKS.insert(0, task)
    return {"code": 0, "message": "任务创建成功", "data": task}

@app.post("/api/v1/tasks/{task_id}/pause")
def pause_task(task_id: str):
    for t in TASKS:
        if t["taskId"] == task_id:
            t["state"] = "PAUSED"
            t["version"] += 1
            t["currentStep"] = "用户已触发暂停：执行上下文快照已持久化，独占锁已释放"
            return {"code": 0, "message": "任务已暂停", "data": {"taskId": task_id, "newVersion": t["version"]}}
    raise HTTPException(status_code=404, detail="TASK_NOT_FOUND")

@app.post("/api/v1/tasks/{task_id}/resume")
def resume_task(task_id: str, req: ResumeTaskRequest):
    for t in TASKS:
        if t["taskId"] == task_id:
            if t["version"] != req.expectedVersion:
                raise HTTPException(status_code=409, detail=f"CONCURRENCY_CONFLICT: 期望版本 v{req.expectedVersion} 与当前 v{t['version']} 不一致")
            t["state"] = "RUNNING"
            t["currentStep"] = "已核验版本一致性，重新申请机台锁，任务恢复运行"
            return {"code": 0, "message": "任务成功恢复", "data": t}
    raise HTTPException(status_code=404, detail="TASK_NOT_FOUND")

@app.post("/api/v1/tasks/{task_id}/takeover")
def takeover_task(task_id: str, req: TakeoverRequest):
    for t in TASKS:
        if t["taskId"] == task_id:
            t["state"] = "RUNNING"
            t["progressPercent"] = 85
            t["currentStep"] = f"现场人工修复完成 [{req.fixNotes}]，交回 AI 继续执行"
            t["steps"].append({"name": "现场物理接管排查完毕，解除阻断", "status": "COMPLETED"})
            return {"code": 0, "message": "人工处置完毕，控制权已交回 AI", "data": t}
    raise HTTPException(status_code=404, detail="TASK_NOT_FOUND")

@app.post("/api/v1/tasks/{task_id}/cancel")
def cancel_task(task_id: str):
    for t in TASKS:
        if t["taskId"] == task_id:
            t["state"] = "SUCCEEDED"
            t["progressPercent"] = 100
            t["currentStep"] = "操作员手动终止任务，未发意图作废并归档"
            return {"code": 0, "message": "任务已终止", "data": t}
    raise HTTPException(status_code=404, detail="TASK_NOT_FOUND")

@app.get("/api/v1/approvals")
def list_approvals():
    return {"code": 0, "data": PENDING_APPROVALS}

@app.post("/api/v1/approvals/{approval_id}/sign")
def sign_approval(approval_id: str, req: SignApprovalRequest):
    global PENDING_APPROVALS
    target_appr = None
    for a in PENDING_APPROVALS:
        if a["approvalId"] == approval_id:
            target_appr = a
            break
    
    if not target_appr:
        raise HTTPException(status_code=404, detail="APPROVAL_TICKET_NOT_FOUND")
    
    # 模拟生成一次性消费凭证
    claim_proof = f"claim-{hashlib.sha256(f'{approval_id}:{time.time()}'.encode()).hexdigest()[:12]}"
    
    # 从待审批移除
    PENDING_APPROVALS = [a for a in PENDING_APPROVALS if a["approvalId"] != approval_id]
    
    # 更新对应任务
    for t in TASKS:
        if t["taskId"] == target_appr["taskId"]:
            t["state"] = "RUNNING"
            t["progressPercent"] = 85
            t["currentStep"] = f"总工张文华已数字会签 (单次有效凭证: {claim_proof})，正在安全下发配方至焊接机"
            t["steps"][2]["status"] = "COMPLETED"
            t["steps"][3]["status"] = "IN_PROGRESS"
            break
            
    # 追加审计日志
    new_audit = {
        "id": f"AUD-{int(time.time() * 1000) % 10000}",
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "tenantId": "tenant-precision-mfg-01",
        "operator": "张文华 (ROLE_CHIEF_ENGINEER)",
        "action": "APPROVE_DUAL_SIGN",
        "target": approval_id,
        "hash": hashlib.sha256(f"AUDIT:{approval_id}:{claim_proof}".encode()).hexdigest()
    }
    AUDIT_LOGS.insert(0, new_audit)
    
    return {
        "code": 0,
        "message": "审批会签通过，已安全颁发 claim_proof 凭证",
        "data": {
            "approvalId": approval_id,
            "claimProof": claim_proof,
            "auditLogId": new_audit["id"]
        }
    }

@app.post("/api/v1/approvals/{approval_id}/reject")
def reject_approval(approval_id: str, req: RejectApprovalRequest):
    global PENDING_APPROVALS
    PENDING_APPROVALS = [a for a in PENDING_APPROVALS if a["approvalId"] != approval_id]
    return {"code": 0, "message": f"审批单已驳回: {req.reason}"}

@app.get("/api/v1/audit/logs")
def list_audit_logs():
    return {"code": 0, "data": AUDIT_LOGS}

@app.get("/api/v1/connectors")
def list_connectors():
    return {"code": 0, "data": CONNECTORS}

# 状态全景演示真实 HTTP 状态码端点 (用于测试前端对真实 403 / 504 / 200 的反应)
@app.get("/api/v1/demo/state/{state_type}")
def demo_http_state(state_type: str):
    if state_type == "FORBIDDEN":
        return JSONResponse(
            status_code=403,
            content={
                "code": 403,
                "error": "PERMISSION_DENIED",
                "message": "403 访问被拒绝：需要具备 ROLE_CHIEF_ENGINEER 权限方可读取核心工艺配方"
            }
        )
    elif state_type == "ERROR":
        return JSONResponse(
            status_code=504,
            content={
                "code": 504,
                "error": "GATEWAY_TIMEOUT",
                "message": "504 网关超时：远程工业 Modbus 连接器 (192.168.10.24:502) 无响应，已自动退避熔断"
            }
        )
    elif state_type == "EMPTY":
        return {"code": 0, "data": []}
    return {
        "code": 0,
        "message": "正常业务载荷",
        "data": {"status": "HEALTHY", "activeOrders": 142}
    }

# =====================================================================
# 4. 静态文件挂载 (提供 Apple HIG 完整前端页面)
# =====================================================================

STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")
if os.path.exists(STATIC_DIR):
    app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")

