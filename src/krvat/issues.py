"""오류를 사람과 에이전트가 함께 읽을 수 있는 한 가지 모양으로 만든다."""


class KrvatError(Exception):
    def __init__(self, issues):
        self.issues = issues if isinstance(issues, list) else [issues]
        super().__init__("; ".join(i["message"] for i in self.issues))


def issue(code, message, *, fix="", severity="error", **where):
    out = {"code": code, "severity": severity, "message": message}
    out.update({k: v for k, v in where.items() if v is not None})
    if fix:
        out["fix"] = fix
    return out
