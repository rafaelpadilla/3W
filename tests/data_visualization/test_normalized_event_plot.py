import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from ThreeWToolkit.core.dataset_outputs import DatasetOutputs
from ThreeWToolkit.data_visualization import NormalizedEventPlot


def test_normalized_event_plot_normalizes_each_signal_on_shared_y_scale(
    mock_dataset_factory,
):
    dataset = mock_dataset_factory(num_events=1, num_sensors=2, num_timesteps_range=4)
    dataset.events[0] = DatasetOutputs(
        signal=pd.DataFrame({"small": [1, 2, 3, 4], "large": [100, 200, 300, 400]}),
        label=pd.Series([0, 0, 101, 1]),
    )

    fig, ax = NormalizedEventPlot(dataset).plot()

    assert len(ax.lines) == 2
    assert np.allclose(ax.lines[0].get_ydata(), [0, 1 / 3, 2 / 3, 1])
    assert np.allclose(ax.lines[1].get_ydata(), [0, 1 / 3, 2 / 3, 1])
    assert len(ax.patches) == 4
    assert ax.get_ylim() == (-0.05, 1.05)
    assert ax.get_title() == ""
    assert ax.get_legend() is None
    assert ax.get_xlabel() == "Sample"
    assert ax.get_ylabel() == ""
    assert all(label.get_visible() for label in ax.get_xticklabels())
    assert all(label.get_visible() for label in ax.get_yticklabels())
    plt.close(fig)


def test_normalized_event_plot_uses_existing_axes(mock_dataset_factory):
    dataset = mock_dataset_factory(num_events=1, num_sensors=1, num_timesteps_range=3)
    fig, ax = plt.subplots()

    returned_fig, returned_ax = NormalizedEventPlot(dataset).plot(ax=ax)

    assert returned_fig is fig
    assert returned_ax is ax
    plt.close(fig)


def test_normalized_event_plot_can_show_title_and_legend(mock_dataset_factory):
    dataset = mock_dataset_factory(num_events=1, num_sensors=1, num_timesteps_range=3)

    fig, ax = NormalizedEventPlot(
        dataset,
        title="Fault 2",
        show_legend=True,
    ).plot()

    assert ax.get_title() == "Fault 2"
    assert ax.get_legend() is not None
    assert [text.get_text() for text in ax.get_legend().get_texts()] == [
        "normal",
        "transient",
        "fault",
    ]
    plt.close(fig)


def test_normalized_event_plot_can_hide_axis_scales(mock_dataset_factory):
    dataset = mock_dataset_factory(num_events=1, num_sensors=1, num_timesteps_range=3)

    fig, ax = NormalizedEventPlot(
        dataset,
        show_x_scale=False,
        show_y_scale=False,
    ).plot()

    assert all(not label.get_visible() for label in ax.get_xticklabels())
    assert all(not label.get_visible() for label in ax.get_yticklabels())
    plt.close(fig)


def test_normalized_event_plot_rejects_invalid_event_index(mock_dataset_factory):
    dataset = mock_dataset_factory(num_events=1)

    visualizer = NormalizedEventPlot(dataset, event_index=1)

    try:
        visualizer.plot()
    except IndexError as error:
        assert "outside dataset" in str(error)
    else:
        raise AssertionError("Expected an IndexError for an invalid event index")


def test_normalized_event_plot_saves_pdf(mock_dataset_factory, tmp_path):
    dataset = mock_dataset_factory(num_events=1, num_sensors=1, num_timesteps_range=3)
    output_path = NormalizedEventPlot(dataset).save_pdf(tmp_path / "event")

    assert output_path == tmp_path / "event.pdf"
    assert output_path.exists()
