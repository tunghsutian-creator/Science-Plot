"""Independent drawing requests for the scripted reference client only."""

from . import atlas_data as data


def example(case):
    name = data.TABLES[case][-1 if case == data.FLOW else 0][0]
    fig = dict(name="Fig1a", source=f"prepared/{name}.csv")
    figures = [fig]
    if case in (data.CURTAIN, data.SURFACE, data.SHADOW):
        fig.update(x=0, y=1, z=2, panel_size="120x75")
    if case == data.CURTAIN:
        fig.update(rule_id="waterfall_3d")
    elif case == data.SURFACE:
        fig.update(
            rule_id="surface_3d",
            floor_contour=dict(enabled=True),
            points=dict(
                binding_id="samples",
                source="prepared/observed.csv",
                x=0,
                y=1,
                z=2,
                drop_lines="floor",
            ),
        )
    elif case == data.SHADOW:
        fig.update(
            rule_id="scatter_3d",
            color=3,
            wall_projections=dict(xy=True, xz=True, yz=True, drop_lines=True),
        )
    elif case == data.ENERGY:
        fig.update(
            rule_id="energy_pathway",
            x=0,
            y=[2, 3],
            kind_column=1,
            barriers=[{"series": "Cu (eV)", "from": "*COOH", "to": "TS1", "text": "ΔG‡ = 0.60 eV"}],
        )
    elif case == data.ROSE:
        fig.update(
            rule_id="orientation_rose", theta=0, r=1, coordinate=dict(kind="polar", span_deg=180)
        )
    elif case == data.MATRIX:
        fig.update(rule_id="matrix_plot", triangle="split", diagonal="labels", color_range=[-1, 1])
    elif case == data.JOINT:
        fig.update(
            panel_size="90x85",
            joint_plot=dict(
                main=dict(source=fig.pop("source"), x=0, y=1, marks="point"),
                top=dict(
                    source="prepared/hist.csv",
                    x=0,
                    y=1,
                    marks="bar",
                    derived=dict(inputs=["main"], method="histogram"),
                ),
                right=dict(
                    source="prepared/kde.csv",
                    x=0,
                    y=1,
                    marks="line",
                    area_fill=True,
                    derived=dict(inputs=["main"], method="kde"),
                ),
            ),
        )
    elif case == data.FACET:
        fig.update(
            rule_id="ordinary_xy",
            x=2,
            y=3,
            marks="line",
            panel_size="150x112.5",
            facet=dict(rows="Temperature", cols="Sample", strip="bar", context_traces=True),
        )
    elif case == data.MIRROR:
        fig.update(
            x=0, panel_size="120x85", mirror=dict(axis="y", top=[dict(y=1)], bottom=[dict(y=2)])
        )
        figures.append(
            dict(
                name="Fig1b",
                rule_id="ordinary_xy",
                source="prepared/range.csv",
                x=0,
                y=1,
                panel_size="150x112.5",
                limits=dict(x=[0, 100], y=[0, 100]),
                axis_break=dict(axis="y", ranges=[[10, 35], [50, 80]]),
            )
        )
    elif case == data.FLOW:
        fig.update(rule_id="alluvial_flow")
    elif case == data.PARALLEL:
        fig.update(
            rule_id="parallel_coordinates",
            axes=[dict(column=i + 1, name=k, unit=u) for i, (k, u) in enumerate(data.AXES)],
            highlight_samples=["S07", "S12"],
        )
    elif case == data.BATCH:
        fig.update(
            name="Fig1b",
            rule_id="categorical",
            source="prepared/dense.csv",
            x=0,
            y=[1, 2],
            panel_size="88x55",
            y_label="Strength (MPa)",
            decorations=[dict(type="bracket", x1="A:Cold", x2="B:Hot", y=10, text="***")],
        )
    return figures


def reference(case, call):
    figures = example(case)
    if case in (data.ENERGY, data.FLOW):
        item = figures[0].copy()
        if case == data.ENERGY:
            item["barriers"] = [dict(item["barriers"][0], text="ΔG‡ = 0.88 eV")]
        else:
            item["source"] = "prepared/draft.csv"
        try:
            call("study_propose", kind="create", figures=[item])
        except ValueError:
            pass
        else:
            raise AssertionError("Negative control was not rejected.")
    if case == data.BATCH:
        call(
            "study_propose",
            kind="batch",
            steps=[
                dict(kind="adjust", panel="Fig1a", patch={"layer:main:*.line_width_pt": 1.2}),
                dict(kind="create", figures=figures),
                dict(
                    kind="compose",
                    group="Fig1",
                    cells=[
                        dict(kind="panel", panel=n, row=0, col=i * 3)
                        for i, n in enumerate(["Fig1a", "Fig1b"])
                    ],
                ),
            ],
        )
        call("study_brief", scope="revision_queue")
        return call("study_propose", kind="retarget", target_journal="wiley")
    return call("study_propose", kind="create", figures=figures)
