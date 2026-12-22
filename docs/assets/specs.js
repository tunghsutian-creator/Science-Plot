const requests = [
  {
    "op": "propose",
    "kind": "create",
    "figures": [
      {
        "name": "Fig1a",
        "rule_id": "composite_plot",
        "panel_size": "120x55",
        "legend": false,
        "x": "Dose",
        "y": "Response",
        "x_label": "Sample",
        "y_label": "Response",
        "layers": [
          {
            "type": "polygon",
            "source": "prepared/density.csv",
            "group": "Group",
            "label": "Density",
            "derived": {
              "method": "Gaussian KDE",
              "inputs": [
                2
              ],
              "params": {
                "bandwidth": 0.8
              }
            }
          },
          {
            "type": "box",
            "source": "prepared/response.csv",
            "boxes": {
              "1": {
                "whisker_low": 9.5,
                "whisker_high": 15.3,
                "mean": 12.575,
                "q1": 11.325000000000001,
                "median": 12.65,
                "q3": 13.675
              },
              "2": {
                "whisker_low": 12.6,
                "whisker_high": 17.6,
                "mean": 15.15,
                "q1": 13.674999999999999,
                "median": 15.35,
                "q3": 16.424999999999997
              },
              "3": {
                "whisker_low": 14.2,
                "whisker_high": 21.1,
                "mean": 17.391666666666666,
                "q1": 15.350000000000001,
                "median": 17.5,
                "q3": 19.049999999999997
              },
              "4": {
                "whisker_low": 16.9,
                "whisker_high": 22.4,
                "mean": 19.6,
                "q1": 18.075,
                "median": 19.9,
                "q3": 20.875
              }
            },
            "label": "Replicates"
          },
          {
            "type": "bracket",
            "x1": 1,
            "x2": 4,
            "y": 24.8,
            "text": "***",
            "derived": {
              "method": "Two-sided exact permutation of means",
              "inputs": [
                2
              ],
              "params": {
                "groups": [
                  1,
                  4
                ],
                "p": 7.39602301050679e-07
              }
            }
          }
        ]
      },
      {
        "name": "Fig1b",
        "rule_id": "composite_plot",
        "panel_size": "60x55",
        "legend": false,
        "coordinate": "polar",
        "theta": "Angle",
        "r": "Order",
        "source": "prepared/orientation.csv",
        "polar": {
          "unit": "deg",
          "radius": 1
        },
        "layers": [
          {
            "type": "polygon",
            "label": "Order",
            "opacity": 0.35
          },
          {
            "type": "line",
            "label": "Profile",
            "closed": true
          }
        ]
      },
      {
        "name": "Fig1c",
        "rule_id": "composite_plot",
        "panel_size": "120x55",
        "legend": false,
        "x": "Fraction",
        "y": "Temperature",
        "x_unit": "%",
        "y_unit": "°C",
        "x_label": "Fraction (%)",
        "y_label": "Temperature (°C)",
        "layers": [
          {
            "type": "contour",
            "source": "prepared/field.csv",
            "z": "Order",
            "z_label": "Order",
            "label": "Field",
            "color_range": [
              0,
              1
            ],
            "levels": [
              0.1,
              0.2,
              0.3,
              0.4,
              0.5,
              0.6,
              0.7,
              0.8,
              0.9
            ]
          },
          {
            "type": "polygon",
            "source": "prepared/boundary.csv",
            "opacity": 0.18,
            "label": "Domain",
            "derived": {
              "method": "Reference ellipse",
              "inputs": [
                1
              ],
              "params": {
                "center": [
                  33,
                  48
                ],
                "radii": [
                  16,
                  15
                ]
              }
            }
          },
          {
            "type": "annotation",
            "at": [
              33,
              48
            ],
            "text": "I"
          }
        ]
      },
      {
        "name": "Fig1d",
        "rule_id": "composite_plot",
        "panel_size": "60x55",
        "legend": false,
        "coordinate": "ternary",
        "label_orientation": "horizontal",
        "source": "prepared/mixtures.csv",
        "a": "A",
        "b": "B",
        "c": "C",
        "layers": [
          {
            "type": "contour",
            "label": "Yield",
            "z": "Yield",
            "triangles": [
              [
                0,
                9,
                1
              ],
              [
                9,
                10,
                1
              ],
              [
                1,
                10,
                2
              ],
              [
                10,
                11,
                2
              ],
              [
                2,
                11,
                3
              ],
              [
                11,
                12,
                3
              ],
              [
                3,
                12,
                4
              ],
              [
                12,
                13,
                4
              ],
              [
                4,
                13,
                5
              ],
              [
                13,
                14,
                5
              ],
              [
                5,
                14,
                6
              ],
              [
                14,
                15,
                6
              ],
              [
                6,
                15,
                7
              ],
              [
                15,
                16,
                7
              ],
              [
                7,
                16,
                8
              ],
              [
                9,
                17,
                10
              ],
              [
                17,
                18,
                10
              ],
              [
                10,
                18,
                11
              ],
              [
                18,
                19,
                11
              ],
              [
                11,
                19,
                12
              ],
              [
                19,
                20,
                12
              ],
              [
                12,
                20,
                13
              ],
              [
                20,
                21,
                13
              ],
              [
                13,
                21,
                14
              ],
              [
                21,
                22,
                14
              ],
              [
                14,
                22,
                15
              ],
              [
                22,
                23,
                15
              ],
              [
                15,
                23,
                16
              ],
              [
                17,
                24,
                18
              ],
              [
                24,
                25,
                18
              ],
              [
                18,
                25,
                19
              ],
              [
                25,
                26,
                19
              ],
              [
                19,
                26,
                20
              ],
              [
                26,
                27,
                20
              ],
              [
                20,
                27,
                21
              ],
              [
                27,
                28,
                21
              ],
              [
                21,
                28,
                22
              ],
              [
                28,
                29,
                22
              ],
              [
                22,
                29,
                23
              ],
              [
                24,
                30,
                25
              ],
              [
                30,
                31,
                25
              ],
              [
                25,
                31,
                26
              ],
              [
                31,
                32,
                26
              ],
              [
                26,
                32,
                27
              ],
              [
                32,
                33,
                27
              ],
              [
                27,
                33,
                28
              ],
              [
                33,
                34,
                28
              ],
              [
                28,
                34,
                29
              ],
              [
                30,
                35,
                31
              ],
              [
                35,
                36,
                31
              ],
              [
                31,
                36,
                32
              ],
              [
                36,
                37,
                32
              ],
              [
                32,
                37,
                33
              ],
              [
                37,
                38,
                33
              ],
              [
                33,
                38,
                34
              ],
              [
                35,
                39,
                36
              ],
              [
                39,
                40,
                36
              ],
              [
                36,
                40,
                37
              ],
              [
                40,
                41,
                37
              ],
              [
                37,
                41,
                38
              ],
              [
                39,
                42,
                40
              ],
              [
                42,
                43,
                40
              ],
              [
                40,
                43,
                41
              ],
              [
                42,
                44,
                43
              ]
            ],
            "color_range": [
              0,
              1
            ],
            "levels": [
              0.1,
              0.2,
              0.3,
              0.4,
              0.5,
              0.6,
              0.7,
              0.8,
              0.9
            ]
          },
          {
            "type": "scatter",
            "label": "Compositions"
          }
        ]
      },
      {
        "name": "Fig1e",
        "rule_id": "composite_plot",
        "panel_size": "180x55",
        "legend": false,
        "source": "prepared/spectra.csv",
        "x": "Wavenumber",
        "x_unit": "cm⁻¹",
        "x_label": "Wavenumber (cm⁻¹)",
        "y_label": "Intensity",
        "waterfall": {
          "labels": "right",
          "offset_fraction": 0.75
        },
        "layers": [
          {
            "type": "line",
            "y": "T25",
            "label": "25 °C"
          },
          {
            "type": "line",
            "y": "T50",
            "label": "50 °C"
          },
          {
            "type": "line",
            "y": "T75",
            "label": "75 °C"
          },
          {
            "type": "line",
            "y": "T100",
            "label": "100 °C"
          },
          {
            "type": "line",
            "y": "T125",
            "label": "125 °C"
          },
          {
            "type": "line",
            "y": "T150",
            "label": "150 °C"
          },
          {
            "type": "region",
            "axis": "x",
            "range": [
              1090,
              1160
            ]
          }
        ]
      }
    ]
  },
  {
    "op": "propose",
    "kind": "compose",
    "group": "Fig1",
    "cells": [
      {
        "kind": "panel",
        "panel": "Fig1a",
        "row": 0,
        "col": 0
      },
      {
        "kind": "panel",
        "panel": "Fig1b",
        "row": 0,
        "col": 4
      },
      {
        "kind": "panel",
        "panel": "Fig1c",
        "row": 1,
        "col": 0
      },
      {
        "kind": "panel",
        "panel": "Fig1d",
        "row": 1,
        "col": 4
      },
      {
        "kind": "panel",
        "panel": "Fig1e",
        "row": 2,
        "col": 0
      }
    ]
  }
];
