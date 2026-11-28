"""Authenticated observations for Git-delivered public content; no content CRUD."""

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool


class Migration(BaseModel):
    model_config = ConfigDict(extra="forbid")
    asset_ids: list[str] = Field(min_length=1, max_length=1000)


class Enabled(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: StrictBool


def create_content_admin_router(service, content, admin):
    router = APIRouter(prefix="/api/admin/content")

    @router.get("/overview")
    def overview(request: Request):
        admin.session(request, required=True)
        catalog = content.catalog() if content.ready else {}
        from .publication import publication_status

        home = catalog.get("home") or {}
        featured = next(
            (
                item
                for item in catalog.get("looks", [])
                if item["id"] == home.get("featured_look_id")
            ),
            None,
        )
        return {
            "revision": catalog.get("revision"),
            "content_ready": content.ready,
            "import_error": getattr(content, "import_error", None),
            "look_count": len(catalog.get("looks", [])),
            "model_count": len(content.admin_models()) if content.ready else 0,
            "home": home,
            "featured_title": featured.get("title") if featured else None,
            "publication": publication_status(request.app.state.settings.data_dir, catalog),
            "cdn": service.overview(),
        }

    @router.get("/looks/{look_id}/delivery")
    def look_delivery(request: Request, look_id: int):
        admin.session(request, required=True)
        delivery = content.public_look_delivery(look_id)
        service.asset_delivery_status(delivery["assets"])
        delivery["cdn_configured"] = service.config_status()["configured"]
        settings = request.app.state.settings
        scheme = "https" if settings.secure_cookies else request.url.scheme
        delivery["public_origin"] = f"{scheme}://{settings.public_host}"
        return delivery

    @router.get("/models")
    def models(request: Request):
        admin.session(request, required=True)
        items = content.admin_models() if content.ready else []
        for model in items:
            if model.get("preview_available"):
                source = f"/api/admin/content/models/{model['model_id']}/reference"
                model["source_url"] = model["image_url"] = source
                model["reference"].update(source_url=source, image_url=source)
        return {"models": items}

    @router.get("/models/{model_id}/reference")
    def model_reference(request: Request, model_id: str):
        admin.session(request, required=True)
        items = content.admin_models() if content.ready else []
        model = next((item for item in items if item["model_id"] == model_id), None)
        if not model or not model.get("preview_available"):
            raise HTTPException(404, "not_found:Model preview is unavailable")
        data, _ = content.asset(model["reference"]["asset_id"])
        return Response(data, media_type="image/webp")

    @router.post("/cdn/jobs/{job_id}/retry")
    def retry(request: Request, job_id: int):
        admin.session(request, required=True, mutate=True)
        try:
            return service.retry(job_id)
        except ValueError:
            raise HTTPException(
                409,
                "cdn_retry:Only definitive failures for the current provider can be retried; unknown uploads require manual review",
            ) from None

    @router.get("/cdn/jobs")
    def cdn_jobs(
        request: Request,
        offset: int = Query(default=0, ge=0, le=2147483647),
        limit: int = Query(default=25, ge=1, le=100),
        status: str = Query(default="all", max_length=20),
    ):
        admin.session(request, required=True)
        try:
            return service.list_jobs(offset, limit, status)
        except ValueError:
            raise HTTPException(422, "cdn_status:Invalid job status") from None

    @router.post("/cdn/upload")
    def cdn_upload(request: Request, data: Enabled):
        admin.session(request, required=True, mutate=True)
        try:
            return service.set_upload(data.enabled)
        except ValueError:
            raise HTTPException(409, "cdn_upload:Configure Qiniu before changing uploads") from None

    @router.post("/cdn/retry")
    def retry_failed(request: Request):
        admin.session(request, required=True, mutate=True)
        try:
            return service.retry_failed()
        except ValueError:
            raise HTTPException(409, "cdn_retry:Configure Qiniu before bulk retry") from None

    @router.post("/cdn/probe")
    def probe_bucket(request: Request):
        admin.session(request, required=True, mutate=True)
        try:
            return service.probe_bucket()
        except ValueError:
            raise HTTPException(
                409, "cdn_probe:Configure Qiniu before checking the Bucket"
            ) from None

    @router.post("/cdn/verify")
    def verify_pending(request: Request):
        admin.session(request, required=True, mutate=True)
        try:
            return service.queue_verification()
        except ValueError:
            raise HTTPException(409, "cdn_verify:Configure Qiniu before verification") from None

    @router.post("/cdn/distribution")
    def distribution(request: Request, data: Enabled):
        admin.session(request, required=True, mutate=True)
        try:
            return service.set_distribution(data.enabled)
        except ValueError:
            raise HTTPException(
                409, "cdn_distribution:Configure Qiniu and verify an active image before enabling"
            ) from None

    @router.post("/cdn/jobs/{job_id}/verify")
    def verify(request: Request, job_id: int):
        admin.session(request, required=True, mutate=True)
        try:
            return service.verify_unknown(job_id)
        except ValueError:
            raise HTTPException(
                409,
                "cdn_verify:No recorded unknown object for the current provider; manual provider review required",
            ) from None

    @router.post("/cdn/migrate")
    def migrate(request: Request, data: Migration):
        admin.session(request, required=True, mutate=True)
        try:
            return service.migrate(data.asset_ids)
        except ValueError:
            raise HTTPException(
                409,
                "cdn_migrate:Select active public assets and configure a provider before migration",
            ) from None

    return router
