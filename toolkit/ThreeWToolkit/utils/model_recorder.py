import logging
import pickle
from pathlib import Path
from ..core.base_models import BaseModels
from ..core.base_transform import BaseTransform
from ..models.sklearn_models import SklearnModels
from ..models.torch_models import TorchModels
from ..constants import CHECKPOINT_DIR
from ..signing import read_verified, sign_file

logger = logging.getLogger(__name__)


class ModelRecorder:
    """Utility for saving and loading models to/from CHECKPOINT_DIR."""

    @staticmethod
    def save_transform(
        transform: BaseTransform, filename: str | Path, *, sign: bool = True
    ) -> Path:
        """
        Save a transform to CHECKPOINT_DIR. Supports Pickle (.pkl).

        Args:
            transform: Trained transform object.
            filename: File name (saved inside CHECKPOINT_DIR).
            sign: Write a GPG signature next to the file.

        Returns:
            Full path where transform was saved.
        """
        path = Path(filename)
        if not path.is_absolute():
            CHECKPOINT_DIR.mkdir(parents=True, exist_ok=True)
            path = CHECKPOINT_DIR / Path(filename).name

        with path.open("wb") as f:
            pickle.dump(transform, f)
        if sign:
            sign_file(path)

        logger.info("Transform saved to %s", path)
        return path

    @staticmethod
    def load_transform(
        filename: str | Path, *, verify_signature: bool = True
    ) -> BaseTransform:
        """
        Load a transform from CHECKPOINT_DIR, verifying its signature.

        Args:
            filename: File name (looked up in CHECKPOINT_DIR if not absolute).
            verify_signature: Check the signature before unpickling.
        Returns:
            Loaded transform.
        """
        path = Path(filename)
        if not path.is_absolute():
            path = CHECKPOINT_DIR / path.name

        transform = pickle.loads(read_verified(path, verify_signature=verify_signature))

        logger.info("Transform loaded from %s", path)
        return transform

    @staticmethod
    def save_model(
        model: BaseModels, filename: str | Path, *, sign: bool = True
    ) -> Path:
        """
        Save a model to CHECKPOINT_DIR. Supports PyTorch and scikit-learn.

        Args:
            model: Trained model object.
            filename: File name (saved inside CHECKPOINT_DIR).
            sign: Write a GPG signature next to the file.

        Returns:
            Full path where model was saved, including the extension
            the model added if ``filename`` had none.
        """
        path = Path(filename)
        if not path.is_absolute():
            CHECKPOINT_DIR.mkdir(parents=True, exist_ok=True)
            path = CHECKPOINT_DIR / Path(filename).name

        path = model.save(path, sign=sign)
        logger.info("Model saved to %s", path)
        return path

    @staticmethod
    def load_model(
        filename: str | Path,
        model_type: type[BaseModels] | None = None,
        *,
        verify_signature: bool = True,
    ) -> BaseModels:
        """
        Load a model from CHECKPOINT_DIR. Supports PyTorch (.pt, .pth) and Pickle (.pkl).

        Args:
            filename: File name (looked up in CHECKPOINT_DIR if not absolute).
            model_type: Model class for loading (optional, can be inferred from file extension).
            verify_signature: Check the signature before unpickling.

        Returns:
            Loaded model.
        """
        path = Path(filename)
        if not path.is_absolute():
            path = CHECKPOINT_DIR / path.name

        if model_type is not None:
            model = model_type.load(path, verify_signature=verify_signature)
        else:  # Infer model type from file extension
            if path.suffix in {".pt", ".pth"}:
                logger.debug(
                    "Inferring model type as TorchModels based on file extension %s",
                    path.suffix,
                )
                model = TorchModels.load(path, verify_signature=verify_signature)
            elif path.suffix in {".pkl", ".pickle"}:
                logger.debug(
                    "Inferring model type as SklearnModels based on file extension %s",
                    path.suffix,
                )
                model = SklearnModels.load(path, verify_signature=verify_signature)
            else:
                raise ValueError(
                    "Unsupported file extension for loading model. Supported: .pt, .pth, .pkl, .pickle"
                )
        logger.info("Model loaded from %s", path)
        return model
