"""Действия выпуска и загрузки из принятой версии резюме."""

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Response


ExportFormat = Literal["markdown", "pdf", "docx"]
HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


def export_routes(exports):
    routes = APIRouter(prefix="/api/versions/{version_id}/exports")

    @routes.get("/preview")
    def preview(version_id: UUID, response: Response):
        response.headers.update(HEADERS)
        return exports.preview(str(version_id))

    @routes.get("/preview/pdf")
    def preview_pdf(version_id: UUID):
        return Response(exports.render(str(version_id), "pdf"), media_type="application/pdf",
                        headers={**HEADERS, "Content-Disposition": "inline"})

    @routes.get("")
    def list_exports(version_id: UUID, response: Response):
        response.headers.update(HEADERS)
        return {"exports": exports.list(str(version_id))}

    @routes.post("/{name}", status_code=201)
    def issue(version_id: UUID, name: ExportFormat):
        return exports.issue(str(version_id), name)

    @routes.get("/{artifact_id}/download")
    def download(version_id: UUID, artifact_id: UUID):
        metadata, content = exports.download(str(version_id), str(artifact_id))
        return Response(content, media_type=metadata["media_type"], headers={
            **HEADERS, "Content-Disposition": f'attachment; filename="{metadata["original_name"]}"',
        })

    return routes
