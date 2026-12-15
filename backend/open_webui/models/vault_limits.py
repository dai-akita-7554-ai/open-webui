"""Admin-managed limits for encrypted accounts. Sizes are decimal MB."""

from open_webui.models.config import Config
from pydantic import BaseModel, ConfigDict, Field


class VaultLimits(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    searchSeconds: int = Field(30, ge=1, le=600)
    pdfMB: int = Field(200, ge=1, le=500)
    textMB: int = Field(50, ge=1, le=500)
    sheetMB: int = Field(200, ge=1, le=500)
    imageMB: int = Field(30, ge=1, le=100)
    extractSeconds: int = Field(300, ge=1, le=1800)
    webSeconds: int = Field(30, ge=1, le=300)
    queries: int = Field(5, ge=1, le=20)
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


async def vault_limits() -> VaultLimits:
    return VaultLimits.model_validate(await Config.get('vault.limits', {}))
