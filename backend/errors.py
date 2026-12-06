from .models import Code, Problem


MESSAGES = {
    "INVALID_INPUT": ("请核对请求字段、类型和长度。", False),
    "RATE_LIMITED": ("当前并发或上游额度已达上限，请稍后重试。", True),
    "SOURCE_UNAVAILABLE": ("来源暂不可用。可使用演示快照（demo）或人工测试材料（test）查看。", False),
    "INSUFFICIENT_EVIDENCE": ("没有足够的材料完成本次分析。", False),
    "MODEL_TIMEOUT": ("请求超过处理时限，请重试。", True),
    "MODEL_UNAVAILABLE": ("模型服务尚未配置或暂不可用。", False),
    "INVALID_MODEL_OUTPUT": ("生成结果未通过结构或引用校验。", True),
    "ANALYSIS_NOT_FOUND": ("分析已过期或不存在，请重新分析。", False),
    "DEMO_TOPIC_NOT_FOUND": ("离线模式没有登记这个议题。", False),
    "INTERNAL_ERROR": ("服务暂时无法完成请求。", True),
}


class Failure(Exception):
    def __init__(self, code: Code, status: int = 503):
        super().__init__(code)
        self.status = status
        message, retryable = MESSAGES[code]
        self.problem = Problem(code=code, message=message, retryable=retryable)
