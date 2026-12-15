from typing import Iterable, TypeAlias
from abc import ABC, abstractmethod

from pathlib import Path
from pydantic import BaseModel

import torch

from .base_instantiable import Instantiable

ParamsT: TypeAlias = (
    Iterable[torch.Tensor]
    | Iterable[dict[str, torch.Tensor | int | float | str | bool]]
    | Iterable[tuple[str, torch.Tensor]]
)


class ModelsConfig(BaseModel, Instantiable):
    """Base configuration class for all models."""

    _target: type["BaseModels"]


class BaseModels(ABC):
    """
    Abstract base class for all models.

    Defines the core interface that all models must implement,
    separating model architecture from training logic.
    """

    @property
    def model_name(self) -> str:
        return self.__class__.__name__

    @abstractmethod
    def save(self, filename: str | Path, *, sign: bool = True) -> Path:
        """Save model to disk.

        Args:
            filename: File path where model should be saved.
            sign: Write a GPG signature next to the file (see
                ``ThreeWToolkit.signing``).

        Returns:
            Path to the saved model file.
        """
        pass

    @classmethod
    @abstractmethod
    def load(
        cls, filename: str | Path, *, verify_signature: bool = True
    ) -> "BaseModels":
        """Load model from disk, verifying its signature first.

        Args:
            filename: File path from which to load model.
            verify_signature: Check the signature before unpickling.
                Set to False only for files whose origin you trust.

        Returns:
            Loaded model instance.
        """
        pass
