"""InVEST plugin: Wallpaper Scenarios."""

# Expose the model attributes invest looks for at the package level.
from .model_spec import MODEL_SPEC
from .wallpaper_scenarios import execute, validate

__all__ = ["MODEL_SPEC", "execute", "validate"]
