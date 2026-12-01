from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError, SQLAlchemyError


class Problem(Exception):
    def __init__(self, status: int, code: str, *, payment_id=None, request_outcome=None, retry_after=None):
        self.status = status
        self.code = code
        self.payment_id = payment_id
        self.request_outcome = request_outcome
        self.retry_after = retry_after


def install_handlers(app: FastAPI):
    def response(status, code, *, retry_after=None):
        return JSONResponse({"status": "fail", "errorCode": code}, status_code=status,
                            headers={"Cache-Control": "no-store", **({"Retry-After": str(retry_after)} if retry_after else {})})

    @app.exception_handler(Problem)
    async def problem_handler(request: Request, error: Problem):
        if error.request_outcome is not None:
            return JSONResponse({"status": "fail", "errorCode": error.code, **error.request_outcome},
                                status_code=error.status, headers={"Cache-Control": "no-store"})
        if error.payment_id is not None:
            return JSONResponse({"status": "fail", "errorCode": error.code, "paymentId": error.payment_id},
                                status_code=error.status, headers={"Cache-Control": "no-store"})
        retry_after = error.retry_after
        if retry_after is None and error.status == 429 and request.url.path.startswith("/nadreego/admin/account-deletion"):
            retry_after = 60
        return response(error.status, error.code, retry_after=retry_after)

    @app.exception_handler(RequestValidationError)
    async def invalid_input(request: Request, error: RequestValidationError):
        # Pydantic errors can contain submitted passwords and tokens.
        return response(422, "INVALID_INPUT")

    @app.exception_handler(IntegrityError)
    async def conflict(request: Request, error: IntegrityError):
        return response(409, "DATA_CONFLICT")

    @app.exception_handler(SQLAlchemyError)
    async def database_error(request: Request, error: SQLAlchemyError):
        if getattr(request.state, "deletion_saved", False):
            return response(503, "DELETION_OUTCOME_UNKNOWN")
        return response(503, "DATABASE_UNAVAILABLE")
