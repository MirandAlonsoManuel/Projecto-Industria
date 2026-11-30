from __future__ import annotations

from fastapi import APIRouter, File, Query, UploadFile, WebSocket

from app.api.http_errors import to_http_error as _http_error
from app.schemas.inference import (
    AnomalyResponse,
    ClassificationResponse,
    LocalizationResponse,
    ModelInfo,
    OCRResponse,
)
from app.services.camera_session_manager import camera_session_manager
from app.services.detections import normalize_detections
from app.services.image_service import ImageInputError, decode_image, resolve_roi_request
from app.services.inference_lifecycle import inference_lifecycle
from app.services.inference_service import inference_service
from app.services.model_status import with_engine_status
from app.services.roi_resolver import resolve_roi_absolute, roi_points_from_xywh
from app.services.stream_control import RoiOutOfFrame, StreamControl
from app.services.stream_runner import INFERENCE_TIMEOUT_S, serve_camera_stream

router = APIRouter(tags=["inference"])


@router.get("/models", response_model=list[ModelInfo])
def list_models() -> list[dict]:
    # Además de cada modelo, informa si el motor está listo, apagado o en error.
    return with_engine_status(inference_service.list_models(), inference_lifecycle.get_status())


@router.post("/inference/localization", response_model=LocalizationResponse)
async def localization(
    image: UploadFile = File(...),
    model_id: str | None = Query(default=None),
    conf: float = Query(default=0.25, ge=0.0, le=1.0),
    iou: float = Query(default=0.45, ge=0.0, le=1.0),
    x1: float | None = Query(default=None, description="Coordenada absoluta izquierda de la ROI."),
    y1: float | None = Query(default=None, description="Coordenada absoluta superior de la ROI."),
    x2: float | None = Query(default=None, description="Coordenada absoluta derecha de la ROI."),
    y2: float | None = Query(default=None, description="Coordenada absoluta inferior de la ROI."),
    clamp: bool = Query(default=False, description="Si la ROI excede el frame, limitarla al borde en vez de rechazarla."),
) -> dict:
    try:
        frame = decode_image(await image.read())
        cropped, roi_value, offset = resolve_roi_absolute(frame, x1, y1, x2, y2, clamp=clamp)
        selected, detections = inference_service.localize(cropped, model_id, conf, iou, offset)
        height, width = frame.shape[:2]
        return {
            "model_id": selected,
            "image_width": width,
            "image_height": height,
            "roi": roi_value,
            "roi_points": roi_points_from_xywh(roi_value),
            "detections": detections,
        }
    except Exception as exc:
        raise _http_error(exc) from exc


@router.post("/inference/classification", response_model=ClassificationResponse)
async def classification(
    image: UploadFile = File(...),
    model_id: str | None = Query(default=None),
    top_k: int = Query(default=5, ge=1, le=20),
    x1: float | None = Query(default=None, description="Coordenada absoluta izquierda de la ROI."),
    y1: float | None = Query(default=None, description="Coordenada absoluta superior de la ROI."),
    x2: float | None = Query(default=None, description="Coordenada absoluta derecha de la ROI."),
    y2: float | None = Query(default=None, description="Coordenada absoluta inferior de la ROI."),
    clamp: bool = Query(default=False, description="Si la ROI excede el frame, limitarla al borde en vez de rechazarla."),
) -> dict:
    try:
        frame = decode_image(await image.read())
        cropped, roi_value, _ = resolve_roi_absolute(frame, x1, y1, x2, y2, clamp=clamp)
        selected, predictions = inference_service.classify(cropped, model_id, top_k)
        return {
            "model_id": selected,
            "roi": roi_value,
            "roi_points": roi_points_from_xywh(roi_value),
            "predictions": predictions,
        }
    except Exception as exc:
        raise _http_error(exc) from exc


@router.post("/inference/ocr", response_model=OCRResponse)
async def ocr(
    image: UploadFile = File(...),
    model_id: str | None = Query(default=None),
    x1: float | None = Query(default=None, description="Coordenada absoluta izquierda de la ROI."),
    y1: float | None = Query(default=None, description="Coordenada absoluta superior de la ROI."),
    x2: float | None = Query(default=None, description="Coordenada absoluta derecha de la ROI."),
    y2: float | None = Query(default=None, description="Coordenada absoluta inferior de la ROI."),
    clamp: bool = Query(default=False, description="Si la ROI excede el frame, limitarla al borde en vez de rechazarla."),
) -> dict:
    try:
        frame = decode_image(await image.read())
        cropped, roi_value, offset = resolve_roi_absolute(frame, x1, y1, x2, y2, clamp=clamp)
        selected, results = inference_service.ocr(cropped, model_id, offset)
        return {
            "model_id": selected,
            "roi": roi_value,
            "roi_points": roi_points_from_xywh(roi_value),
            "results": results,
        }
    except Exception as exc:
        raise _http_error(exc) from exc


@router.post("/inference/anomaly", response_model=AnomalyResponse)
async def anomaly(
    image: UploadFile = File(...),
    reference_image: UploadFile = File(...),
    model_id: str | None = Query(default=None),
    difference_threshold: int | None = Query(default=None, ge=0, le=255),
    x1: float | None = Query(default=None, description="Coordenada absoluta izquierda de la ROI."),
    y1: float | None = Query(default=None, description="Coordenada absoluta superior de la ROI."),
    x2: float | None = Query(default=None, description="Coordenada absoluta derecha de la ROI."),
    y2: float | None = Query(default=None, description="Coordenada absoluta inferior de la ROI."),
    clamp: bool = Query(default=False, description="Si la ROI excede el frame, limitarla al borde en vez de rechazarla."),
) -> dict:
    try:
        frame = decode_image(await image.read())
        reference = decode_image(await reference_image.read())
        cropped, roi_value, offset = resolve_roi_absolute(frame, x1, y1, x2, y2, clamp=clamp)
        reference_cropped, _, _ = resolve_roi_absolute(reference, x1, y1, x2, y2, clamp=clamp)
        selected, score, regions = inference_service.anomaly_reference(
            cropped,
            reference_cropped,
            model_id,
            difference_threshold,
            offset,
        )
        return {
            "model_id": selected,
            "roi": roi_value,
            "roi_points": roi_points_from_xywh(roi_value),
            "anomaly_score": score,
            "regions": regions,
        }
    except Exception as exc:
        raise _http_error(exc) from exc


@router.websocket("/ws/inference-stream")
async def inference_stream(
    websocket: WebSocket,
    camera_id: str = Query(default="0"),
    model_id: str | None = Query(default=None),
    conf: float = Query(default=0.25, ge=0.0, le=1.0),
    iou: float = Query(default=0.45, ge=0.0, le=1.0),
    infer_every_n_frames: int = Query(default=3, ge=1, le=120),
    inference_timeout_s: float = Query(default=INFERENCE_TIMEOUT_S, gt=0, le=5.0),
    roi: str | None = Query(default=None),
    x1: int | None = Query(default=None),
    y1: int | None = Query(default=None),
    x2: int | None = Query(default=None),
    y2: int | None = Query(default=None),
) -> None:
    # Estado de control de ESTA conexión (ROI activa, update_roi). La ROI de la
    # URL es solo la inicial; si es inválida no se cierra el socket (ver
    # StreamControl.set_initial_roi).
    control = StreamControl()
    control.set_initial_roi(roi, x1, y1, x2, y2)

    def infer(frame, active_roi) -> list[dict]:
        # La captura entrega el frame completo; la ROI se aplica solo aquí.
        height, width = frame.shape[:2]
        if active_roi is None:
            cropped, offset = frame, (0, 0)
        else:
            ax1, ay1, ax2, ay2 = active_roi
            try:
                cropped, _, offset = resolve_roi_request(frame, None, ax1, ay1, ax2, ay2)
            except ImageInputError as exc:
                raise RoiOutOfFrame(str(exc)) from exc
        _, detections = inference_service.localize(cropped, model_id, conf, iou, offset)
        # Coordenadas absolutas del frame original, recortadas a sus límites.
        return normalize_detections(detections, width, height)

    await serve_camera_stream(
        websocket,
        camera_session_manager,
        camera_id,
        "Cámara detectada. Iniciando inferencia.",
        infer=infer,
        infer_every_n_frames=infer_every_n_frames,
        inference_timeout_s=inference_timeout_s,
        control=control,
    )
