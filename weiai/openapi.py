"""OpenAPI 3.1 specification for the weiAI local HTTP v1 API (M7.7)."""
from __future__ import annotations


def build_openapi_spec(host: str = "127.0.0.1:8765") -> dict:
    return {
        "openapi": "3.1.0",
        "info": {
            "title": "weiAI Autonomous Training & Decision API",
            "version": "8.1.0",
            "description": (
                "本机训练工作台 HTTP v1 接口。所有 /api/v1/* 请求需携带 "
                "Authorization: Bearer <token>（从 runs/webui/lab-m81-fitted.token 读取）且仅限本机回环访问。"
            ),
        },
        "servers": [{"url": f"http://{host}"}],
        "components": {
            "securitySchemes": {
                "BearerAuth": {"type": "http", "scheme": "bearer"},
            },
            "schemas": {
                "CreateJobRequest": {
                    "type": "object",
                    "properties": {
                        "difficulty": {"type":"integer","minimum":1,"maximum":20,"description":"独立规程等级。省略时使用当前工作台难度，初始默认 13。"},
                        "goal": {
                            "type": "string",
                            "enum": ["winrate", "target_50", "boss", "stability"],
                            "default": "winrate",
                        },
                        "preset": {"type": "string", "enum": ["quick", "standard", "deep"]},
                        "cycles": {"type": "integer", "minimum": 1, "maximum": 100},
                        "durationMinutes": {"type": "integer", "minimum": 1, "maximum": 1440},
                        "maxGames": {"type": "integer", "minimum": 1, "maximum": 50000},
                        "targetWinRate": {"type": "number", "minimum": 1, "maximum": 100},
                        "stopNoImprove": {"type": "integer", "minimum": 0, "maximum": 20},
                        "resourceMode": {
                            "type": "string",
                            "enum": ["low", "balanced", "high", "unattended"],
                            "default": "balanced",
                        },
                        "workers": {"type": "integer", "minimum": 1, "maximum": 6},
                    },
                },
                "BudgetPatchRequest": {
                    "type": "object",
                    "properties": {
                        "cycles": {"type": "integer", "minimum": 1, "maximum": 100},
                        "durationMinutes": {"type": "integer", "minimum": 1, "maximum": 1440},
                        "maxGames": {"type": "integer", "minimum": 1, "maximum": 50000},
                        "targetWinRate": {"type": "number", "minimum": 1, "maximum": 100},
                        "stopNoImprove": {"type": "integer", "minimum": 0, "maximum": 20},
                        "resourceMode": {"type": "string", "enum": ["low", "balanced", "high", "unattended"]},
                    },
                },
                "CandidateSubmitRequest": {
                    "type": "object",
                    "required": ["name", "params"],
                    "properties": {
                        "name": {"type": "string"},
                        "params": {"type": "object"},
                        "table": {"type": "object"},
                        "evaluateNow": {"type": "boolean", "default": False},
                        "testSeeds": {"type": "integer", "minimum": 4, "maximum": 256, "default": 32},
                    },
                },
            },
        },
        "security": [{"BearerAuth": []}],
        "paths": {
            "/api/v1/system": {
                "get": {"summary": "查询本机 CPU、内存、磁盘、供电与动态并发状态", "responses": {"200": {"description": "System status"}}}
            },
            "/api/v1/jobs": {
                "get": {"summary": "查询当前或最近自动训练任务状态", "responses": {"200": {"description": "Job status"}}},
                "post": {
                    "summary": "创建自动训练任务",
                    "requestBody": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/CreateJobRequest"}}}},
                    "responses": {"200": {"description": "Created job status"}},
                },
            },
            "/api/v1/jobs/{id}": {
                "get": {"summary": "查询指定任务详细状态、进度与有效性监控", "responses": {"200": {"description": "Job status"}}},
            },
            "/api/v1/jobs/{id}/pause": {
                "post": {"summary": "安全暂停任务（结算在途对局）", "responses": {"200": {"description": "Paused/pausing status"}}},
            },
            "/api/v1/jobs/{id}/resume": {
                "post": {"summary": "从断点恢复任务", "responses": {"200": {"description": "Resumed status"}}},
            },
            "/api/v1/jobs/{id}/stop": {
                "post": {"summary": "安全停止任务并保存当前最佳成果与报告", "responses": {"200": {"description": "Stopped status"}}},
            },
            "/api/v1/jobs/{id}/budget": {
                "patch": {
                    "summary": "动态修改任务训练预算与资源模式",
                    "requestBody": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/BudgetPatchRequest"}}}},
                    "responses": {"200": {"description": "Updated status"}},
                },
            },
            "/api/v1/jobs/{id}/model": {
                "get": {"summary": "导出任务已采用的策略模型 JSON", "responses": {"200": {"description": "Model JSON"}}},
            },
            "/api/v1/jobs/{id}/report": {
                "get": {"summary": "获取训练分析报告（支持 ?format=markdown|json）", "responses": {"200": {"description": "Training report"}}},
            },
            "/api/v1/jobs/{id}/failures": {
                "get": {"summary": "获取任务失败原因归因与薄弱环节分布", "responses": {"200": {"description": "Failure breakdown"}}},
            },
            "/api/v1/jobs/{id}/comparison": {
                "get": {"summary": "获取新旧策略配对胜负、McNemar 检验与行为变化率", "responses": {"200": {"description": "Paired comparison"}}},
            },
            "/api/v1/models": {
                "get": {"summary": "列出所有已保存模型版本", "responses": {"200": {"description": "Model registry list"}}},
            },
            "/api/v1/models/best": {
                "get": {"summary": "获取历史最佳模型版本", "responses": {"200": {"description": "Best model"}}},
            },
            "/api/v1/models/{versionId}/rollback": {
                "post": {"summary": "一键回滚当前采用策略到指定历史版本", "responses": {"200": {"description": "Rollback result"}}},
            },
            "/api/v1/candidates": {
                "post": {
                    "summary": "提交候选策略配置（可选立即隔离验证或加入候选池）",
                    "requestBody": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/CandidateSubmitRequest"}}}},
                    "responses": {"200": {"description": "Candidate registration/evaluation"}},
                },
            },
            "/api/v1/recommendations": {
                "get": {"summary": "查询 AI 下一步训练建议（离线分析，可选外部分析）", "responses": {"200": {"description": "Recommendations"}}},
            },
            "/api/v1/openapi.json": {
                "get": {"summary": "获取 OpenAPI 3.1 接口文档", "responses": {"200": {"description": "OpenAPI JSON"}}},
            },
        },
    }
