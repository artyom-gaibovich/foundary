"""Извлечение в отдельном процессе с пределами памяти и времени."""

from dataclasses import asdict
import json
import os
import resource
import subprocess
import sys
from threading import Event, Thread

from foundary.common import ApplicationError
from foundary.resumes.application.extraction import ExtractedResumeText, MAX_FILE_BYTES

TIME_LIMIT = 60
MEMORY_LIMIT = 256 * 1024 * 1024
MODULE = "foundary.resumes.infrastructure.extraction_worker"


def resource_error():
    return ApplicationError("EXTRACTION_LIMIT_EXCEEDED", "Извлечение превысило предел времени или памяти. Выберите другой файл.")


def constrain_memory():
    if sys.platform != "darwin":
        resource.setrlimit(resource.RLIMIT_AS, (MEMORY_LIMIT, MEMORY_LIMIT))
        return
    # Darwin не позволяет задать RLIMIT_AS для процесса Python.
    delay = Event()

    def check_peak():
        while not delay.wait(0.01):
            if resource.getrusage(resource.RUSAGE_SELF).ru_maxrss > MEMORY_LIMIT:
                os._exit(1)

    Thread(target=check_peak, daemon=True).start()


class IsolatedResumeTextExtractor:
    def extract(self, file_format: str, content: bytes) -> ExtractedResumeText:
        env = {key: os.environ[key] for key in ("PYTHONPATH", "LANG", "LC_ALL") if key in os.environ}
        try:
            run = subprocess.run(
                [sys.executable, "-m", MODULE, file_format], input=content,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=TIME_LIMIT, check=False, env=env,
            )
        except subprocess.TimeoutExpired:
            raise resource_error() from None
        if run.returncode:
            raise resource_error()
        reply = json.loads(run.stdout)
        if "error" in reply:
            raise ApplicationError(*reply["error"])
        return ExtractedResumeText(reply["text"], reply["parser"], tuple(reply["missing_pages"]))


def main(file_format):
    from foundary.resumes.infrastructure.document_formats import extract, invalid_file

    constrain_memory()
    resource.setrlimit(resource.RLIMIT_CPU, (TIME_LIMIT, TIME_LIMIT))
    try:
        content = sys.stdin.buffer.read(MAX_FILE_BYTES + 1)
        if len(content) > MAX_FILE_BYTES:
            raise ApplicationError("FILE_TOO_LARGE", "Размер файла превышает 10 MiB.", 413)
        result = asdict(extract(file_format, content))
    except ApplicationError as error:
        result = {"error": [error.code, error.message, error.status]}
    except MemoryError:
        error = resource_error()
        result = {"error": [error.code, error.message, error.status]}
    except ImportError:
        result = {"error": ["EXTRACTOR_UNAVAILABLE", "Средство извлечения недоступно.", 503]}
    except Exception:
        error = invalid_file()
        result = {"error": [error.code, error.message, error.status]}
    if sys.platform == "darwin" and resource.getrusage(resource.RUSAGE_SELF).ru_maxrss > MEMORY_LIMIT:
        error = resource_error()
        result = {"error": [error.code, error.message, error.status]}
    sys.stdout.write(json.dumps(result, ensure_ascii=True))


if __name__ == "__main__":
    main(sys.argv[1])
