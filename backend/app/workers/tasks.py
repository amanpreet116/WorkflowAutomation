from app.core.logging import bound_contextvars, get_logger
from app.workers import orchestrator
from app.workers.celery_app import celery_app

logger = get_logger(__name__)


@celery_app.task(name="add_numbers")
def add_numbers(a: int, b: int) -> int:
    """Trivial task used to prove the broker/backend round-trip works."""
    return a + b


@celery_app.task(name="scheduler_tick")
def scheduler_tick() -> dict:
    """Beat-driven: scan workflows and trigger any whose schedule is due now."""
    from app.workers.scheduler import run_scheduler_tick

    logger.info("task.start", task="scheduler_tick")
    summary = run_scheduler_tick()
    logger.info("task.finish", task="scheduler_tick", **summary)
    return summary


@celery_app.task(name="start_workflow_run")
def start_workflow_run(run_id: str) -> None:
    """Kick off a run: create node executions and dispatch level 0."""
    with bound_contextvars(run_id=run_id):
        logger.info("task.start", task="start_workflow_run")
        try:
            orchestrator.start_run(run_id)
        finally:
            logger.info("task.finish", task="start_workflow_run")


@celery_app.task(bind=True, name="execute_node_placeholder", max_retries=3)
def execute_node_placeholder(self, run_id: str, node_id: str) -> None:
    """Placeholder node execution; advances the run to the next level when done."""
    with bound_contextvars(run_id=run_id, node_id=node_id):
        logger.info("task.start", task="execute_node_placeholder")
        try:
            orchestrator.execute_node(self, run_id, node_id)
        finally:
            logger.info(
                "task.finish", task="execute_node_placeholder", retries=self.request.retries
            )


@celery_app.task(bind=True, name="execute_http_request_node", max_retries=3)
def execute_http_request_node(
    self,
    run_id: str,
    node_id: str,
    node_config: dict,
    upstream_outputs: dict,
) -> None:
    """Real HTTP Request node execution; retries transient failures, then
    advances the run when it reaches a terminal state."""
    with bound_contextvars(run_id=run_id, node_id=node_id):
        logger.info("task.start", task="execute_http_request_node")
        try:
            orchestrator.execute_http_request(
                self, run_id, node_id, node_config, upstream_outputs
            )
        finally:
            logger.info(
                "task.finish",
                task="execute_http_request_node",
                retries=self.request.retries,
            )


@celery_app.task(bind=True, name="execute_email_node", max_retries=3)
def execute_email_node(
    self,
    run_id: str,
    node_id: str,
    node_config: dict,
    upstream_outputs: dict,
) -> None:
    """Email Notification node execution; sends mail with retry/backoff."""
    with bound_contextvars(run_id=run_id, node_id=node_id):
        logger.info("task.start", task="execute_email_node")
        try:
            orchestrator.execute_email(
                self, run_id, node_id, node_config, upstream_outputs
            )
        finally:
            logger.info(
                "task.finish", task="execute_email_node", retries=self.request.retries
            )


@celery_app.task(bind=True, name="execute_file_upload_node", max_retries=3)
def execute_file_upload_node(self, run_id: str, node_id: str, node_config: dict) -> None:
    """File Upload node: emit the client-uploaded file_key + metadata downstream."""
    with bound_contextvars(run_id=run_id, node_id=node_id):
        logger.info("task.start", task="execute_file_upload_node")
        try:
            orchestrator.execute_file_upload(self, run_id, node_id, node_config)
        finally:
            logger.info(
                "task.finish",
                task="execute_file_upload_node",
                retries=self.request.retries,
            )


@celery_app.task(bind=True, name="execute_ocr_node", max_retries=3)
def execute_ocr_node(
    self,
    run_id: str,
    node_id: str,
    node_config: dict,
    upstream_outputs: dict,
) -> None:
    """OCR node: extract text from an upstream file; retries transient failures,
    then advances the run when it reaches a terminal state."""
    with bound_contextvars(run_id=run_id, node_id=node_id):
        logger.info("task.start", task="execute_ocr_node")
        try:
            orchestrator.execute_ocr(
                self, run_id, node_id, node_config, upstream_outputs
            )
        finally:
            logger.info(
                "task.finish", task="execute_ocr_node", retries=self.request.retries
            )
