class ApiProblem(Exception):
    """An error answer of the form {"detail": "<readable sentence>", "code": "<short_word>"}.

    The dashboard shows `detail` and can act on `code` (for example by offering
    to send the verification email again).
    """

    def __init__(self, status_code: int, detail: str, code: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail
        self.code = code
