import mimetypes
import os
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from dotenv import load_dotenv

from common.exception import CommonException
from common.trace_info import TraceInfo
from common import project_root
from wizard_common.worker.entity import Task
from omnibox_wizard.worker.functions.file_reader import (
    Convertor,
    FileReader,
    format_content_too_long_message,
)
from omnibox_wizard.worker.worker import Worker
from tests.omnibox_wizard.helper.backend_client import BackendClient
from omnibox_wizard.worker.config import TaskConfig, WorkerConfig

load_dotenv()


@pytest.fixture(scope="function")
def uploaded_file(backend_client: BackendClient) -> dict:
    with tempfile.TemporaryDirectory() as temp_dir:
        filepath: str = os.path.join(temp_dir, "test.md")
        with open(filepath, "w") as f:
            f.write("# Hello Markdown\n\nHello World!\n")
        mimetype, _ = mimetypes.guess_type(filepath)
        parent_id: str = backend_client.parent_id("private")

        with open(filepath, "rb") as f:
            response = backend_client.post(
                f"/api/v1/namespaces/{backend_client.namespace_id}/resources/files",
                files={"file": (filepath, f, mimetype)},
                data={
                    "namespace_id": backend_client.namespace_id,
                    "parent_id": parent_id,
                },
            )
            json_response: dict = response.json()
        yield {"resource_id": json_response["id"], "filepath": filepath}


def test_download_file(backend_client: BackendClient, uploaded_file: dict):
    resource_id: str = uploaded_file["resource_id"]
    filepath: str = uploaded_file["filepath"]
    with backend_client.stream(
        "GET",
        f"/api/v1/namespaces/{backend_client.namespace_id}/resources/files/{resource_id}",
    ) as response:
        response.raise_for_status()
        content_disposition: str = response.headers.get("Content-Disposition")
        filename: str = content_disposition.split('filename="')[-1].rstrip('"')
        with tempfile.TemporaryDirectory() as temp_dir:
            downloaded_filepath = os.path.join(temp_dir, filename)
            with open(downloaded_filepath, "wb") as f:
                for chunk in response.iter_bytes():
                    f.write(chunk)
            with open(filepath) as f:
                raw_content = f.read()
            with open(downloaded_filepath) as f:
                downloaded_content = f.read()

            assert raw_content == downloaded_content


async def test_file_reader(worker: Worker, uploaded_file: str):
    task: Task = Task(
        task_id="test",
        priority=5,
        namespace_id="test",
        user_id="test",
        function="file_reader_text",
        input={"url": uploaded_file},
    )
    processed_task: Task = await worker.process_task(task, worker.get_trace_info(task))
    print(processed_task.output["markdown"])


@pytest.fixture(scope="function")
def convertor(remote_worker_config: WorkerConfig) -> Convertor:
    return Convertor(
        file_content_length_limit=remote_worker_config.task.file_content_length_limit,
        office_operator_base_url=os.environ["OBW_TASK_OFFICE_OPERATOR_BASE_URL"],
        docling_base_url=os.environ["OBW_TASK_DOCLING_BASE_URL"],
    )


@pytest.mark.parametrize(
    "filename",
    [
        # "example.doc",
        # "test.mp3",
        # "test.docx",
        "file_reader/example.txt",
    ],
)
async def test_convertor(convertor: Convertor, filename, trace_info: TraceInfo):
    filepath: str = project_root.path(
        os.path.join("tests/omnibox_wizard/resources/files", filename)
    )
    markdown, images, d = await convertor.convert(filepath)
    print(markdown)


async def test_convertor_rejects_content_above_system_limit(tmp_path):
    limit = TaskConfig().file_content_length_limit
    length = limit + 1
    filepath = tmp_path / "large.txt"
    filepath.write_text("a" * length)

    with pytest.raises(CommonException) as exc:
        await Convertor(file_content_length_limit=limit).convert(
            str(filepath), language="en-US"
        )

    assert exc.value.code == "FILE_CONTENT_TOO_LONG"
    assert exc.value.error == (
        "The current file content (32769 characters) exceeds the system "
        "processing limit (32,768 characters). Please try splitting the document "
        "and uploading it again."
    )


@pytest.mark.parametrize(
    ("language", "expected"),
    [
        (
            "zh-CN",
            "当前文件内容（32769 字符）超过系统可处理上限"
            "（32768 字符），请尝试拆分文档后重新上传。",
        ),
        (
            "en-US",
            "The current file content (32769 characters) exceeds the system "
            "processing limit (32,768 characters). Please try splitting the "
            "document and uploading it again.",
        ),
        (
            None,
            "当前文件内容（32769 字符）超过系统可处理上限"
            "（32768 字符），请尝试拆分文档后重新上传。",
        ),
    ],
)
async def test_file_reader_raises_localized_content_limit_error(
    language: str | None,
    expected: str,
    monkeypatch,
):
    limit = TaskConfig().file_content_length_limit
    length = limit + 1

    async def download(namespace_id: str, resource_id: str, target: str):
        Path(target).write_text("a" * length, encoding="utf-8")

    config = SimpleNamespace(
        backend=SimpleNamespace(base_url="http://unused.invalid"),
        task=TaskConfig(file_content_length_limit=length),
    )
    reader = FileReader(config)
    monkeypatch.setattr(reader, "download", download)
    monkeypatch.setattr(
        "omnibox_wizard.worker.functions.file_reader.check_task_quota",
        AsyncMock(return_value={"file_content_length_limit": limit}),
    )

    task_input = {
        "title": "Large file",
        "original_name": "large.txt",
        "resource_id": "resource-id",
        "mimetype": "text/plain",
    }
    if language:
        task_input["language"] = language
    task = Task(
        id="test",
        priority=5,
        namespace_id="test",
        user_id="test",
        function="file_reader_text",
        input=task_input,
    )

    with pytest.raises(CommonException) as exc:
        await reader.run(task, None)

    assert exc.value.code == "FILE_CONTENT_TOO_LONG"
    assert exc.value.error == expected
    assert "Content too long" not in exc.value.error
    assert "`" not in exc.value.error


def test_format_content_too_long_message_supports_en_and_zh():
    limit = TaskConfig().file_content_length_limit
    length = limit + 19

    assert format_content_too_long_message(length, limit, "en") == (
        "The current file content (32787 characters) exceeds the system "
        "processing limit (32,768 characters). Please try splitting the document "
        "and uploading it again."
    )
    assert format_content_too_long_message(length, limit, "zh") == (
        "当前文件内容（32787 字符）超过系统可处理上限"
        "（32768 字符），请尝试拆分文档后重新上传。"
    )


async def test_convertor_uses_configured_file_content_length_limit(tmp_path):
    limit = 10
    length = limit + 1
    filepath = tmp_path / "large.txt"
    filepath.write_text("a" * length)

    with pytest.raises(CommonException) as exc:
        await Convertor(file_content_length_limit=limit).convert(
            str(filepath), language="en-US"
        )

    assert exc.value.code == "FILE_CONTENT_TOO_LONG"
    assert exc.value.error == (
        "The current file content (11 characters) exceeds the system "
        "processing limit (10 characters). Please try splitting the document "
        "and uploading it again."
    )


def test_file_reader_passes_configured_file_content_length_limit():
    config = SimpleNamespace(
        backend=SimpleNamespace(base_url="http://example.com"),
        task=SimpleNamespace(
            office_operator_base_url=None,
            docling_base_url=None,
            file_content_length_limit=2048,
        ),
    )

    reader = FileReader(config)

    assert reader.convertor.file_content_length_limit == 2048
