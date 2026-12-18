"""Admin-managed limits for encrypted accounts. Sizes are decimal MB."""

from open_webui.models.config import Config
from pydantic import BaseModel, ConfigDict, Field


class VaultLimits(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    searchSeconds: int = Field(30, ge=1, le=600)
    pdfMB: int = Field(200, ge=1, le=500)
    textMB: int = Field(50, ge=1, le=500)
    sheetMB: int = Field(200, ge=1, le=500)
    imageCount: int = Field(32, ge=1, le=32)
    imageMB: int = Field(30, ge=1, le=100)
    extractSeconds: int = Field(300, ge=1, le=1800)
    webSeconds: int = Field(30, ge=1, le=300)
    webRounds: int = Field(10, ge=1, le=10)
    queries: int = Field(0, ge=0)
    totalQueries: int = Field(0, ge=0)
    searchParallel: int = Field(3, ge=1, le=8)
    results: int = Field(10, ge=1, le=50)
    webTotal: int = Field(300, ge=1, le=1800)
    connectSeconds: int = Field(10, ge=1, le=60)
    pageSeconds: int = Field(60, ge=1, le=600)
    webPdfSeconds: int = Field(180, ge=1, le=900)
    pageMB: int = Field(10, ge=1, le=50)
    webPdfMB: int = Field(100, ge=1, le=250)
    pages: int = Field(10, ge=1, le=30)
    parallel: int = Field(3, ge=1, le=8)
    pythonSeconds: int = Field(300, ge=1, le=3600)
    pythonExtend: int = Field(1, ge=0, le=1)
    pythonInputMB: int = Field(200, ge=1, le=500)
    pythonOutputMB: int = Field(100, ge=1, le=200)
    stdoutMB: int = Field(1, ge=1, le=10)
    plots: int = Field(20, ge=1, le=100)
    documentMB: int = Field(200, ge=1, le=500)
    batchMB: int = Field(1000, ge=1, le=5000)
    indexSeconds: int = Field(1800, ge=1, le=7200)
    embedSeconds: int = Field(120, ge=1, le=600)
    retrieveSeconds: int = Field(60, ge=1, le=600)
    topK: int = Field(6, ge=1, le=30)


async def vault_limits() -> VaultLimits:
    return VaultLimits.model_validate(await Config.get('vault.limits', {}))
