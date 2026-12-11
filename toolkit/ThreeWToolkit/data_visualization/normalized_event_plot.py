from pathlib import Path
from typing import cast

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.axes import Axes
from matplotlib.figure import Figure
from matplotlib.patches import Patch

from ..core.base_dataset import BaseDataset
from ..core.base_visualizer import BaseVisualizer


class NormalizedEventPlot(BaseVisualizer):
    """Plot all signals from one dataset event after per-signal normalization.

    Signals are min-max normalized independently within the selected event and
    plotted on the same ``[0, 1]`` Y scale so that sensors with different
    physical ranges can be compared directly. Event labels are rendered as
    background status colors.
    """

    NORMAL_COLOR = "#b7d9b1"
    TRANSIENT_COLOR = "#f4d35e"
    FAILURE_COLOR = "#e88989"

    def __init__(
        self,
        dataset: BaseDataset,
        event_index: int = 0,
        title: str | None = None,
        show_legend: bool = False,
        show_x_scale: bool = True,
        show_y_scale: bool = True,
        transient_offset: int = 100,
        y_padding: float = 0.05,
        figsize: tuple[float, float] = (7.0, 4.0),
        **plot_kwargs,
    ) -> None:
        """Initialize the visualizer for one event in ``dataset``.

        Args:
            dataset: Dataset providing ``DatasetOutputs`` samples.
            event_index: Zero-based event index to render.
            title: Optional plot title.
            show_legend: Whether to display the signal legend.
            show_x_scale: Whether to display the numeric X-axis tick labels.
            show_y_scale: Whether to display the numeric Y-axis tick labels.
            transient_offset: Offset used by 3W for transient labels.
            y_padding: Padding added above and below the normalized ``[0, 1]``
                signal range.
            figsize: Figure size used when an Axes is not provided.
            **plot_kwargs: Additional arguments forwarded to ``Axes.plot``.
        """
        if not isinstance(dataset, BaseDataset):
            raise TypeError("dataset must be an instance of BaseDataset")
        if not isinstance(event_index, int):
            raise TypeError("event_index must be an integer")
        if event_index < 0:
            raise ValueError("event_index must be non-negative")
        if not isinstance(transient_offset, int):
            raise TypeError("transient_offset must be an integer")
        if not isinstance(y_padding, (int, float)) or y_padding < 0:
            raise ValueError("y_padding must be a non-negative number")
        if (
            not isinstance(figsize, tuple)
            or len(figsize) != 2
            or any(
                not isinstance(value, (int, float)) or value <= 0
                for value in figsize
            )
        ):
            raise ValueError("figsize must be a tuple of two positive numbers")

        self.dataset = dataset
        self.event_index = event_index
        self.title = title
        self.show_legend = show_legend
        self.show_x_scale = show_x_scale
        self.show_y_scale = show_y_scale
        self.transient_offset = transient_offset
        self.y_padding = float(y_padding)
        self.figsize = figsize
        self.plot_kwargs = plot_kwargs

    @staticmethod
    def _normalize_signal(signal: pd.Series) -> pd.Series:
        """Normalize one signal to ``[0, 1]`` while preserving missing values."""
        numeric = pd.to_numeric(signal, errors="coerce")
        minimum = numeric.min(skipna=True)
        maximum = numeric.max(skipna=True)

        if pd.isna(minimum) or pd.isna(maximum):
            return pd.Series(np.nan, index=signal.index, dtype=float)
        if minimum == maximum:
            return pd.Series(
                np.where(numeric.notna(), 0.5, np.nan),
                index=signal.index,
                dtype=float,
            )
        return (numeric - minimum) / (maximum - minimum)

    def _status_color(self, label: object) -> str:
        """Return the background color for a 3W label."""
        if pd.isna(label) or int(label) == 0:
            return self.NORMAL_COLOR
        if int(label) >= self.transient_offset:
            return self.TRANSIENT_COLOR
        return self.FAILURE_COLOR

    def _status_spans(
        self, labels: pd.Series, length: int
    ) -> list[tuple[int, int, str]]:
        """Group consecutive labels into index ranges and status colors."""
        if labels.empty:
            return [(0, length, self.NORMAL_COLOR)]

        values = labels.reset_index(drop=True).reindex(range(length))
        spans: list[tuple[int, int, str]] = []
        start = 0
        current_color = self._status_color(values.iloc[0])

        for index in range(1, length):
            color = self._status_color(values.iloc[index])
            if color != current_color:
                spans.append((start, index, current_color))
                start = index
                current_color = color
        spans.append((start, length, current_color))
        return spans

    def plot(self, ax: Axes | None = None) -> tuple[Figure, Axes]:
        """Render the selected event with normalized, vertically offset signals."""
        if self.event_index >= len(self.dataset):
            raise IndexError(
                f"event_index {self.event_index} is outside dataset of length "
                f"{len(self.dataset)}"
            )

        event = self.dataset[self.event_index]
        signal = event.signal
        if not isinstance(signal, pd.DataFrame):
            raise TypeError("dataset event signal must be a pandas DataFrame")
        if signal.empty or signal.shape[1] == 0:
            raise ValueError("dataset event contains no signals to plot")

        if ax is None:
            fig, ax = plt.subplots(figsize=self.figsize)
        else:
            fig = cast(Figure, ax.get_figure())

        labels = event.label
        if labels is None:
            labels = pd.Series([0] * len(signal), index=signal.index)
        if not isinstance(labels, pd.Series):
            labels = pd.Series(labels, index=signal.index)

        spans = self._status_spans(labels, len(signal))
        lower_y = -self.y_padding
        upper_y = 1.0 + self.y_padding
        for start, end, color in spans:
            ax.axvspan(start, max(start, end - 1), color=color, alpha=0.22, zorder=0)

        # axhspan provides the requested horizontal status background for the
        # event's predominant status while axvspan preserves label transitions.
        predominant_color = max(
            (color for _, _, color in spans),
            key=lambda color: sum(span_color == color for _, _, span_color in spans),
        )
        ax.axhspan(
            lower_y, upper_y, color=predominant_color, alpha=0.08, zorder=0
        )

        for column in signal.columns:
            normalized = self._normalize_signal(signal[column])
            ax.plot(
                np.arange(len(normalized)),
                normalized.to_numpy(),
                zorder=2,
                **self.plot_kwargs,
            )

        ax.set_xlim(0, max(len(signal) - 1, 1))
        ax.set_ylim(lower_y, upper_y)
        ax.set_xlabel("")
        ax.set_ylabel("")
        ax.tick_params(
            axis="x", which="both", labelbottom=self.show_x_scale
        )
        ax.tick_params(
            axis="y", which="both", labelleft=self.show_y_scale
        )
        if self.title is not None:
            ax.set_title(self.title)
        ax.grid(True, axis="x", alpha=0.3)
        if self.show_legend:
            status_legend = [
                Patch(facecolor=self.NORMAL_COLOR, alpha=0.22, label="normal"),
                Patch(facecolor=self.TRANSIENT_COLOR, alpha=0.22, label="transient"),
                Patch(facecolor=self.FAILURE_COLOR, alpha=0.22, label="fault"),
            ]
            ax.legend(
                handles=status_legend,
                loc="center right",
            )
        fig.tight_layout()
        return fig, ax

    def save_pdf(self, path: str | Path, fig: Figure | None = None) -> Path:
        """Save the visualization as a PDF and return the resolved path."""
        output_path = Path(path)
        if output_path.suffix.lower() != ".pdf":
            output_path = output_path.with_suffix(".pdf")
        output_path.parent.mkdir(parents=True, exist_ok=True)

        if fig is None:
            fig, _ = self.plot()
        fig.savefig(output_path, format="pdf", bbox_inches="tight")
        return output_path
