const requests = [
  {
    "op": "register",
    "raw": [
      {
        "id": "peel_test",
        "path": "raw/peel.csv",
        "kind": "peel"
      }
    ],
    "scripts": [
      {
        "id": "peel",
        "path": "scripts/summarize.py",
        "inputs": [
          "peel_test"
        ],
        "outputs": [
          "prepared/tension/wide.csv"
        ]
      }
    ]
  },
  {
    "op": "propose",
    "kind": "create",
    "figures": [
      {
        "name": "Fig1a",
        "panel_size": "90x55",
        "samples": {
          "A": {
            "legend_label": "0 wt%",
            "category_label": "0",
            "color": "#222222",
            "bar_fill": "#222222",
            "marker": "circle"
          },
          "B": {
            "legend_label": "1 wt%",
            "category_label": "1",
            "color": "#3568C0",
            "bar_fill": "#3568C0",
            "marker": "square"
          },
          "C": {
            "legend_label": "2 wt%",
            "category_label": "2",
            "color": "#2A9D8F",
            "bar_fill": "#2A9D8F",
            "marker": "triangle"
          },
          "D": {
            "legend_label": "3 wt%",
            "category_label": "3",
            "color": "#D99A24",
            "marker": "diamond"
          }
        },
        "bindings": {
          "a": {
            "source": "prepared/tension/film-a.csv",
            "x": 0,
            "y": 1,
            "sample_id": "A",
            "specimen_id": "A-T1"
          },
          "b": {
            "source": "prepared/tension/film-b.csv",
            "x": 0,
            "y": 1,
            "sample_id": "B",
            "specimen_id": "B-T1"
          },
          "stats": {
            "quantity": "Peel force",
            "unit": "N",
            "order": [
              "A",
              "B",
              "C",
              "D"
            ],
            "summary": {
              "source": "prepared/tension/wide.csv",
              "sample_id": 0,
              "mean": 1,
              "sd": 2,
              "n": 3
            },
            "replicates": {
              "source": "prepared/tension/raw.csv",
              "sample_id": 0,
              "specimen_id": 1,
              "value": 2
            }
          },
          "c": {
            "source": "prepared/tension/film-c.csv",
            "x": 0,
            "y": 1,
            "sample_id": "C",
            "specimen_id": "C-T1"
          },
          "d": {
            "source": "prepared/tension/film-d.csv",
            "x": 0,
            "y": 1,
            "sample_id": "D",
            "specimen_id": "D-T1"
          }
        },
        "views": [
          {
            "id": "main",
            "rule_id": "tensile_curve",
            "bindings": [
              "a",
              "b",
              "c",
              "d"
            ],
            "marks": "point_line",
            "limits": {
              "x": [
                -9,
                360
              ],
              "y": [
                -1,
                32
              ]
            },
            "ticks": {
              "x": [
                0,
                100,
                200,
                300
              ],
              "y": [
                0,
                10,
                20,
                30
              ]
            },
            "marker_every": 110
          },
          {
            "id": "bar",
            "rule_id": "categorical",
            "bindings": [
              "stats"
            ],
            "projection": {
              "error_color": "#222222"
            },
            "limits": {
              "y": [
                0,
                8.3
              ]
            },
            "ticks": {
              "y": [
                0,
                4,
                8
              ]
            },
            "placement": {
              "parent_view": "main",
              "anchor": "bottom-right",
              "size_mm": [
                33,
                15.35
              ],
              "margins_mm": [
                10,
                1.6,
                1.1,
                1.75
              ],
              "padding_mm": 2.12
            },
            "axis_layout": {
              "x": {
                "ticks_visible": false,
                "tick_labels_visible": false,
                "label_visible": false
              }
            },
            "container": {
              "background": "transparent",
              "frame_sides": {
                "top": false,
                "right": false,
                "bottom": true,
                "left": true
              }
            },
            "bar_panel_fraction": 0.15
          }
        ],
        "shared_legend": {
          "anchor_view": "main",
          "location": "top-left",
          "order": [
            "A",
            "B",
            "C",
            "D"
          ],
          "columns": 2
        }
      },
      {
        "bindings": {
          "source:0": {
            "source": "prepared/spectra/spectra.csv",
            "y_quantity": "Intensity",
            "x_unit": "cm⁻¹",
            "label": "0 wt%",
            "x_quantity": "abscissa",
            "columns": {
              "x": "Wavenumber",
              "y": "A"
            },
            "sample_id": "A"
          },
          "source:1": {
            "source": "prepared/spectra/spectra.csv",
            "y_quantity": "Intensity",
            "x_unit": "cm⁻¹",
            "label": "1 wt%",
            "x_quantity": "abscissa",
            "columns": {
              "x": "Wavenumber",
              "y": "B"
            },
            "sample_id": "B"
          },
          "source:2": {
            "source": "prepared/spectra/spectra.csv",
            "y_quantity": "Intensity",
            "x_unit": "cm⁻¹",
            "label": "2 wt%",
            "x_quantity": "abscissa",
            "columns": {
              "x": "Wavenumber",
              "y": "C"
            },
            "sample_id": "C"
          },
          "source:3": {
            "source": "prepared/spectra/spectra.csv",
            "y_quantity": "Intensity",
            "x_unit": "cm⁻¹",
            "label": "3 wt%",
            "x_quantity": "abscissa",
            "columns": {
              "x": "Wavenumber",
              "y": "D"
            },
            "sample_id": "D"
          }
        },
        "views": [
          {
            "y_label": "Intensity",
            "legend": false,
            "waterfall": {
              "labels": "right",
              "offset_fraction": 0.94
            },
            "x_label": "Wavenumber (cm⁻¹)",
            "id": "main",
            "layers": [
              {
                "binding_id": "source:0",
                "marks": [
                  {
                    "type": "line"
                  }
                ]
              },
              {
                "binding_id": "source:1",
                "marks": [
                  {
                    "type": "line"
                  }
                ]
              },
              {
                "binding_id": "source:2",
                "marks": [
                  {
                    "type": "line"
                  }
                ]
              },
              {
                "binding_id": "source:3",
                "marks": [
                  {
                    "type": "line"
                  }
                ]
              }
            ],
            "decorations": [
              {
                "type": "region",
                "axis": "x",
                "range": [
                  1544,
                  1612
                ]
              }
            ]
          }
        ],
        "name": "Fig1b",
        "panel_size": "90x55",
        "samples": {
          "A": {
            "legend_label": "0 wt%",
            "color": "#222222"
          },
          "B": {
            "legend_label": "1 wt%",
            "color": "#3568C0"
          },
          "C": {
            "legend_label": "2 wt%",
            "color": "#2A9D8F"
          },
          "D": {
            "legend_label": "3 wt%",
            "color": "#D99A24"
          }
        }
      },
      {
        "panel_size": "60x55",
        "name": "Fig1c",
        "bindings": {
          "A": {
            "source": "prepared/rheology/A.csv",
            "x": 0,
            "y": "complex_viscosity",
            "label": "0 wt%",
            "sample_id": "A"
          },
          "B": {
            "source": "prepared/rheology/B.csv",
            "x": 0,
            "y": "complex_viscosity",
            "label": "1 wt%",
            "sample_id": "B"
          },
          "C": {
            "source": "prepared/rheology/C.csv",
            "x": 0,
            "y": "complex_viscosity",
            "label": "2 wt%",
            "sample_id": "C"
          },
          "D": {
            "source": "prepared/rheology/D.csv",
            "x": 0,
            "y": "complex_viscosity",
            "label": "3 wt%",
            "sample_id": "D"
          }
        },
        "views": [
          {
            "id": "main",
            "rule_id": "rheology_frequency_sweep",
            "bindings": [
              "A",
              "B",
              "C",
              "D"
            ],
            "legend": true
          }
        ],
        "samples": {
          "A": {
            "legend_label": "0 wt%",
            "color": "#222222",
            "marker": "circle"
          },
          "B": {
            "legend_label": "1 wt%",
            "color": "#3568C0",
            "marker": "square"
          },
          "C": {
            "legend_label": "2 wt%",
            "color": "#2A9D8F",
            "marker": "triangle"
          },
          "D": {
            "legend_label": "3 wt%",
            "color": "#D99A24",
            "marker": "diamond"
          }
        }
      },
      {
        "name": "Fig1d",
        "panel_size": "60x55",
        "bindings": {
          "Araw": {
            "source": "prepared/peel/Araw.csv",
            "sample_id": "A"
          },
          "AKDE": {
            "source": "prepared/peel/AKDE.csv",
            "sample_id": "A",
            "derived": {
              "inputs": [
                "Araw"
              ],
              "method": "KDE",
              "params": {
                "bandwidth": 0.158,
                "width": 0.2844,
                "offset": 0.105
              }
            }
          },
          "Aquantiles": {
            "source": "prepared/peel/Aquantiles.csv",
            "sample_id": "A",
            "derived": {
              "inputs": [
                "Araw"
              ],
              "method": "quantiles",
              "params": {
                "indices": [
                  0,
                  7,
                  14,
                  21,
                  28
                ],
                "offset": 0.105
              }
            }
          },
          "Amedian": {
            "source": "prepared/peel/Amedian.csv",
            "sample_id": "A",
            "derived": {
              "inputs": [
                "Araw"
              ],
              "method": "median",
              "params": {
                "indices": [
                  0,
                  7,
                  14,
                  21,
                  28
                ],
                "offset": 0.105
              }
            }
          },
          "Astrip": {
            "source": "prepared/peel/Astrip.csv",
            "sample_id": "A",
            "derived": {
              "inputs": [
                "Araw"
              ],
              "method": "Strip offset",
              "params": {
                "base": -0.322,
                "amplitude": 0.068,
                "step": 2.38
              }
            }
          },
          "Braw": {
            "source": "prepared/peel/Braw.csv",
            "sample_id": "B"
          },
          "BKDE": {
            "source": "prepared/peel/BKDE.csv",
            "sample_id": "B",
            "derived": {
              "inputs": [
                "Braw"
              ],
              "method": "KDE",
              "params": {
                "bandwidth": 0.267,
                "width": 0.2844,
                "offset": 0.105
              }
            }
          },
          "Bquantiles": {
            "source": "prepared/peel/Bquantiles.csv",
            "sample_id": "B",
            "derived": {
              "inputs": [
                "Braw"
              ],
              "method": "quantiles",
              "params": {
                "indices": [
                  0,
                  7,
                  14,
                  21,
                  28
                ],
                "offset": 0.105
              }
            }
          },
          "Bmedian": {
            "source": "prepared/peel/Bmedian.csv",
            "sample_id": "B",
            "derived": {
              "inputs": [
                "Braw"
              ],
              "method": "median",
              "params": {
                "indices": [
                  0,
                  7,
                  14,
                  21,
                  28
                ],
                "offset": 0.105
              }
            }
          },
          "Bstrip": {
            "source": "prepared/peel/Bstrip.csv",
            "sample_id": "B",
            "derived": {
              "inputs": [
                "Braw"
              ],
              "method": "Strip offset",
              "params": {
                "base": -0.322,
                "amplitude": 0.068,
                "step": 2.38
              }
            }
          },
          "Craw": {
            "source": "prepared/peel/Craw.csv",
            "sample_id": "C"
          },
          "CKDE": {
            "source": "prepared/peel/CKDE.csv",
            "sample_id": "C",
            "derived": {
              "inputs": [
                "Craw"
              ],
              "method": "KDE",
              "params": {
                "bandwidth": 0.31,
                "width": 0.2844,
                "offset": 0.105
              }
            }
          },
          "Cquantiles": {
            "source": "prepared/peel/Cquantiles.csv",
            "sample_id": "C",
            "derived": {
              "inputs": [
                "Craw"
              ],
              "method": "quantiles",
              "params": {
                "indices": [
                  0,
                  7,
                  14,
                  21,
                  28
                ],
                "offset": 0.105
              }
            }
          },
          "Cmedian": {
            "source": "prepared/peel/Cmedian.csv",
            "sample_id": "C",
            "derived": {
              "inputs": [
                "Craw"
              ],
              "method": "median",
              "params": {
                "indices": [
                  0,
                  7,
                  14,
                  21,
                  28
                ],
                "offset": 0.105
              }
            }
          },
          "Cstrip": {
            "source": "prepared/peel/Cstrip.csv",
            "sample_id": "C",
            "derived": {
              "inputs": [
                "Craw"
              ],
              "method": "Strip offset",
              "params": {
                "base": -0.322,
                "amplitude": 0.068,
                "step": 2.38
              }
            }
          },
          "Draw": {
            "source": "prepared/peel/Draw.csv",
            "sample_id": "D"
          },
          "DKDE": {
            "source": "prepared/peel/DKDE.csv",
            "sample_id": "D",
            "derived": {
              "inputs": [
                "Draw"
              ],
              "method": "KDE",
              "params": {
                "bandwidth": 0.39,
                "width": 0.2844,
                "offset": 0.105
              }
            }
          },
          "Dquantiles": {
            "source": "prepared/peel/Dquantiles.csv",
            "sample_id": "D",
            "derived": {
              "inputs": [
                "Draw"
              ],
              "method": "quantiles",
              "params": {
                "indices": [
                  0,
                  7,
                  14,
                  21,
                  28
                ],
                "offset": 0.105
              }
            }
          },
          "Dmedian": {
            "source": "prepared/peel/Dmedian.csv",
            "sample_id": "D",
            "derived": {
              "inputs": [
                "Draw"
              ],
              "method": "median",
              "params": {
                "indices": [
                  0,
                  7,
                  14,
                  21,
                  28
                ],
                "offset": 0.105
              }
            }
          },
          "Dstrip": {
            "source": "prepared/peel/Dstrip.csv",
            "sample_id": "D",
            "derived": {
              "inputs": [
                "Draw"
              ],
              "method": "Strip offset",
              "params": {
                "base": -0.322,
                "amplitude": 0.068,
                "step": 2.38
              }
            }
          }
        },
        "samples": {
          "A": {
            "legend_label": "0 wt%",
            "color": "#222222"
          },
          "B": {
            "legend_label": "1 wt%",
            "color": "#3568C0"
          },
          "C": {
            "legend_label": "2 wt%",
            "color": "#2A9D8F"
          },
          "D": {
            "legend_label": "3 wt%",
            "color": "#D99A24"
          }
        },
        "script": "scripts/compute.py",
        "views": [
          {
            "id": "distributions",
            "limits": {
              "x": [
                -0.55,
                3.55
              ],
              "y": [
                0,
                8.9
              ]
            },
            "ticks": {
              "x": [
                0,
                1,
                2,
                3
              ],
              "y": [
                0,
                2,
                4,
                6,
                8
              ]
            },
            "layers": [
              {
                "binding_id": "Araw",
                "mappings": {
                  "x": 0,
                  "y": 1
                },
                "marks": [
                  "point"
                ],
                "visible": false
              },
              {
                "binding_id": "AKDE",
                "mappings": {
                  "x": 0,
                  "y": 1
                },
                "marks": [
                  "polygon"
                ]
              },
              {
                "binding_id": "Aquantiles",
                "mappings": {
                  "x": 0,
                  "y": 1,
                  "group_id": 2
                },
                "marks": [
                  {
                    "type": "line",
                    "style": {
                      "line_style": "solid"
                    }
                  }
                ],
                "overlay_of": "AKDE"
              },
              {
                "binding_id": "Amedian",
                "mappings": {
                  "x": 0,
                  "y": 1
                },
                "marks": [
                  {
                    "type": "point",
                    "style": {
                      "marker": "circle",
                      "marker_fill_color": "#ffffff"
                    }
                  }
                ],
                "overlay_of": "AKDE"
              },
              {
                "binding_id": "Astrip",
                "mappings": {
                  "x": 0,
                  "y": 1
                },
                "marks": [
                  {
                    "type": "point",
                    "style": {
                      "marker": "circle",
                      "marker_opacity": 0.45
                    }
                  }
                ]
              },
              {
                "binding_id": "Braw",
                "mappings": {
                  "x": 0,
                  "y": 1
                },
                "marks": [
                  "point"
                ],
                "visible": false
              },
              {
                "binding_id": "BKDE",
                "mappings": {
                  "x": 0,
                  "y": 1
                },
                "marks": [
                  "polygon"
                ]
              },
              {
                "binding_id": "Bquantiles",
                "mappings": {
                  "x": 0,
                  "y": 1,
                  "group_id": 2
                },
                "marks": [
                  {
                    "type": "line",
                    "style": {
                      "line_style": "solid"
                    }
                  }
                ],
                "overlay_of": "BKDE"
              },
              {
                "binding_id": "Bmedian",
                "mappings": {
                  "x": 0,
                  "y": 1
                },
                "marks": [
                  {
                    "type": "point",
                    "style": {
                      "marker": "circle",
                      "marker_fill_color": "#ffffff"
                    }
                  }
                ],
                "overlay_of": "BKDE"
              },
              {
                "binding_id": "Bstrip",
                "mappings": {
                  "x": 0,
                  "y": 1
                },
                "marks": [
                  {
                    "type": "point",
                    "style": {
                      "marker": "circle",
                      "marker_opacity": 0.45
                    }
                  }
                ]
              },
              {
                "binding_id": "Craw",
                "mappings": {
                  "x": 0,
                  "y": 1
                },
                "marks": [
                  "point"
                ],
                "visible": false
              },
              {
                "binding_id": "CKDE",
                "mappings": {
                  "x": 0,
                  "y": 1
                },
                "marks": [
                  "polygon"
                ]
              },
              {
                "binding_id": "Cquantiles",
                "mappings": {
                  "x": 0,
                  "y": 1,
                  "group_id": 2
                },
                "marks": [
                  {
                    "type": "line",
                    "style": {
                      "line_style": "solid"
                    }
                  }
                ],
                "overlay_of": "CKDE"
              },
              {
                "binding_id": "Cmedian",
                "mappings": {
                  "x": 0,
                  "y": 1
                },
                "marks": [
                  {
                    "type": "point",
                    "style": {
                      "marker": "circle",
                      "marker_fill_color": "#ffffff"
                    }
                  }
                ],
                "overlay_of": "CKDE"
              },
              {
                "binding_id": "Cstrip",
                "mappings": {
                  "x": 0,
                  "y": 1
                },
                "marks": [
                  {
                    "type": "point",
                    "style": {
                      "marker": "circle",
                      "marker_opacity": 0.45
                    }
                  }
                ]
              },
              {
                "binding_id": "Draw",
                "mappings": {
                  "x": 0,
                  "y": 1
                },
                "marks": [
                  "point"
                ],
                "visible": false
              },
              {
                "binding_id": "DKDE",
                "mappings": {
                  "x": 0,
                  "y": 1
                },
                "marks": [
                  "polygon"
                ]
              },
              {
                "binding_id": "Dquantiles",
                "mappings": {
                  "x": 0,
                  "y": 1,
                  "group_id": 2
                },
                "marks": [
                  {
                    "type": "line",
                    "style": {
                      "line_style": "solid"
                    }
                  }
                ],
                "overlay_of": "DKDE"
              },
              {
                "binding_id": "Dmedian",
                "mappings": {
                  "x": 0,
                  "y": 1
                },
                "marks": [
                  {
                    "type": "point",
                    "style": {
                      "marker": "circle",
                      "marker_fill_color": "#ffffff"
                    }
                  }
                ],
                "overlay_of": "DKDE"
              },
              {
                "binding_id": "Dstrip",
                "mappings": {
                  "x": 0,
                  "y": 1
                },
                "marks": [
                  {
                    "type": "point",
                    "style": {
                      "marker": "circle",
                      "marker_opacity": 0.45
                    }
                  }
                ]
              }
            ],
            "axis_layout": {
              "x": {
                "minor_ticks_visible": false
              }
            }
          }
        ]
      },
      {
        "panel_size": "60x55",
        "name": "Fig1e",
        "bindings": {
          "A": {
            "source": "prepared/damping/A.csv",
            "x": 0,
            "y": "tan",
            "label": "0 wt%",
            "sample_id": "A"
          },
          "B": {
            "source": "prepared/damping/B.csv",
            "x": 0,
            "y": "tan",
            "label": "1 wt%",
            "sample_id": "B"
          },
          "C": {
            "source": "prepared/damping/C.csv",
            "x": 0,
            "y": "tan",
            "label": "2 wt%",
            "sample_id": "C"
          },
          "D": {
            "source": "prepared/damping/D.csv",
            "x": 0,
            "y": "tan",
            "label": "3 wt%",
            "sample_id": "D"
          }
        },
        "views": [
          {
            "id": "main",
            "rule_id": "dma_temperature_sweep",
            "bindings": [
              "A",
              "B",
              "C",
              "D"
            ],
            "legend": true,
            "marks": "point_line",
            "marker_every": 27
          }
        ],
        "samples": {
          "A": {
            "legend_label": "0 wt%",
            "color": "#222222",
            "marker": "circle"
          },
          "B": {
            "legend_label": "1 wt%",
            "color": "#3568C0",
            "marker": "square"
          },
          "C": {
            "legend_label": "2 wt%",
            "color": "#2A9D8F",
            "marker": "triangle"
          },
          "D": {
            "legend_label": "3 wt%",
            "color": "#D99A24",
            "marker": "diamond"
          }
        }
      },
      {
        "name": "Fig1f",
        "source": "prepared/xrd.csv",
        "x": 0,
        "y": 1,
        "z": 2,
        "panel_size": "90x55",
        "rule_id": "waterfall_3d",
        "field_palette": "viridis",
        "color_by": "y"
      },
      {
        "name": "Fig1g",
        "source": "prepared/grid.csv",
        "x": 0,
        "y": 1,
        "z": 2,
        "panel_size": "90x55",
        "rule_id": "surface_3d",
        "floor_contour": {
          "enabled": true
        },
        "points": {
          "binding_id": "samples",
          "source": "prepared/observed.csv",
          "x": 0,
          "y": 1,
          "z": 2,
          "drop_lines": "floor"
        }
      },
      {
        "name": "Fig2a",
        "panel_size": "120x55",
        "bindings": {
          "field": {
            "source": "prepared/transport/grid.csv",
            "x": 0,
            "y": 1,
            "z": 2
          },
          "top": {
            "source": "prepared/transport/top.csv",
            "x_quantity": "time",
            "derived": {
              "inputs": [
                "field"
              ],
              "method": "sum",
              "params": {
                "over": "y"
              }
            }
          },
          "right": {
            "source": "prepared/transport/right.csv",
            "y_quantity": "distance",
            "derived": {
              "inputs": [
                "field"
              ],
              "method": "sum",
              "params": {
                "over": "x"
              }
            }
          }
        },
        "grid": {
          "row_weights": [
            18.8,
            36.2
          ],
          "column_weights": [
            3,
            1
          ],
          "gap_x_mm": 1,
          "gap_y_mm": 0
        },
        "views": [
          {
            "id": "field",
            "rule_id": "heatmap",
            "bindings": [
              "field"
            ],
            "color_scale_id": "intensity",
            "placement": {
              "row": 1,
              "column": 0
            }
          },
          {
            "id": "top",
            "limits": {
              "x": [
                -0.5,
                160.5
              ],
              "y": [
                -1,
                22
              ]
            },
            "ticks": {
              "y": [
                0,
                20
              ]
            },
            "placement": {
              "row": 0,
              "column": 0
            },
            "axis_layout": {
              "x": {
                "label_visible": false,
                "tick_labels_visible": false,
                "visible": true,
                "ticks_visible": false
              },
              "y": {
                "label_visible": true
              }
            },
            "layers": [
              {
                "binding_id": "top",
                "mappings": {
                  "x": 0,
                  "y": 1
                },
                "marks": [
                  "line"
                ]
              }
            ]
          },
          {
            "id": "right",
            "limits": {
              "y": [
                -0.5,
                60.5
              ],
              "x": [
                -1,
                31
              ]
            },
            "ticks": {
              "x": [
                0,
                15,
                30
              ]
            },
            "placement": {
              "row": 1,
              "column": 1
            },
            "axis_layout": {
              "y": {
                "label_visible": false,
                "tick_labels_visible": false
              }
            },
            "layers": [
              {
                "binding_id": "right",
                "mappings": {
                  "x": 0,
                  "y": 1
                },
                "marks": [
                  "line"
                ]
              }
            ]
          }
        ],
        "share_scales": [
          {
            "axis": "x",
            "views": [
              "field",
              "top"
            ],
            "align": true
          },
          {
            "axis": "y",
            "views": [
              "field",
              "right"
            ],
            "align": true
          }
        ]
      },
      {
        "panel_size": "60x55",
        "bindings": {
          "transfers": {
            "source": "prepared/paths/moves.csv",
            "x_quantity": "X",
            "y_quantity": "Y"
          },
          "flow0": {
            "source": "prepared/paths/flow0.csv",
            "sample_id": "A",
            "space": "layout",
            "derived": {
              "inputs": [
                "transfers"
              ],
              "method": "Flow geometry",
              "params": {
                "start": 17,
                "end": 17,
                "amount": 3
              }
            }
          },
          "flow1": {
            "source": "prepared/paths/flow1.csv",
            "sample_id": "A",
            "space": "layout",
            "derived": {
              "inputs": [
                "transfers"
              ],
              "method": "Flow geometry",
              "params": {
                "start": 12,
                "end": 10,
                "amount": 5
              }
            }
          },
          "flow2": {
            "source": "prepared/paths/flow2.csv",
            "sample_id": "B",
            "space": "layout",
            "derived": {
              "inputs": [
                "transfers"
              ],
              "method": "Flow geometry",
              "params": {
                "start": 8,
                "end": 8,
                "amount": 2
              }
            }
          },
          "flow3": {
            "source": "prepared/paths/flow3.csv",
            "sample_id": "B",
            "space": "layout",
            "derived": {
              "inputs": [
                "transfers"
              ],
              "method": "Flow geometry",
              "params": {
                "start": 6,
                "end": 4,
                "amount": 2
              }
            }
          },
          "flow4": {
            "source": "prepared/paths/flow4.csv",
            "sample_id": "C",
            "space": "layout",
            "derived": {
              "inputs": [
                "transfers"
              ],
              "method": "Flow geometry",
              "params": {
                "start": 0,
                "end": 0,
                "amount": 4
              }
            }
          },
          "in0": {
            "source": "prepared/paths/in0.csv",
            "sample_id": "A",
            "space": "layout",
            "derived": {
              "inputs": [
                "transfers"
              ],
              "method": "Flow geometry",
              "params": {
                "side": "in",
                "bin": 1
              }
            }
          },
          "in1": {
            "source": "prepared/paths/in1.csv",
            "sample_id": "B",
            "space": "layout",
            "derived": {
              "inputs": [
                "transfers"
              ],
              "method": "Flow geometry",
              "params": {
                "side": "in",
                "bin": 2
              }
            }
          },
          "in2": {
            "source": "prepared/paths/in2.csv",
            "sample_id": "C",
            "space": "layout",
            "derived": {
              "inputs": [
                "transfers"
              ],
              "method": "Flow geometry",
              "params": {
                "side": "in",
                "bin": 3
              }
            }
          },
          "out0": {
            "source": "prepared/paths/out0.csv",
            "sample_id": "A",
            "space": "layout",
            "derived": {
              "inputs": [
                "transfers"
              ],
              "method": "Flow geometry",
              "params": {
                "side": "out",
                "bin": 1
              }
            }
          },
          "out1": {
            "source": "prepared/paths/out1.csv",
            "sample_id": "B",
            "space": "layout",
            "derived": {
              "inputs": [
                "transfers"
              ],
              "method": "Flow geometry",
              "params": {
                "side": "out",
                "bin": 2
              }
            }
          },
          "out2": {
            "source": "prepared/paths/out2.csv",
            "sample_id": "C",
            "space": "layout",
            "derived": {
              "inputs": [
                "transfers"
              ],
              "method": "Flow geometry",
              "params": {
                "side": "out",
                "bin": 3
              }
            }
          },
          "labels": {
            "source": "prepared/paths/labels.csv",
            "space": "layout",
            "derived": {
              "inputs": [
                "transfers"
              ],
              "method": "Bin and total",
              "params": {
                "bins": {
                  "1": "A",
                  "2": "B",
                  "3": "C"
                }
              }
            }
          }
        },
        "samples": {
          "A": {
            "legend_label": "A"
          },
          "B": {
            "legend_label": "B"
          },
          "C": {
            "legend_label": "C"
          }
        },
        "script": "scripts/route.py",
        "views": [
          {
            "id": "transfer",
            "layers": [
              {
                "binding_id": "transfers",
                "mappings": {
                  "x": 0,
                  "y": 2,
                  "group_id": 1
                },
                "marks": [
                  "point"
                ],
                "visible": false
              },
              {
                "binding_id": "flow0",
                "mappings": {
                  "x": 0,
                  "y": 1
                },
                "marks": [
                  {
                    "type": "polygon",
                    "style": {
                      "border_width_pt": 0
                    }
                  }
                ]
              },
              {
                "binding_id": "flow1",
                "mappings": {
                  "x": 0,
                  "y": 1
                },
                "marks": [
                  {
                    "type": "polygon",
                    "style": {
                      "border_width_pt": 0
                    }
                  }
                ]
              },
              {
                "binding_id": "flow2",
                "mappings": {
                  "x": 0,
                  "y": 1
                },
                "marks": [
                  {
                    "type": "polygon",
                    "style": {
                      "border_width_pt": 0
                    }
                  }
                ]
              },
              {
                "binding_id": "flow3",
                "mappings": {
                  "x": 0,
                  "y": 1
                },
                "marks": [
                  {
                    "type": "polygon",
                    "style": {
                      "border_width_pt": 0
                    }
                  }
                ]
              },
              {
                "binding_id": "flow4",
                "mappings": {
                  "x": 0,
                  "y": 1
                },
                "marks": [
                  {
                    "type": "polygon",
                    "style": {
                      "border_width_pt": 0
                    }
                  }
                ]
              },
              {
                "binding_id": "in0",
                "mappings": {
                  "x": 0,
                  "y": 1
                },
                "marks": [
                  "polygon"
                ]
              },
              {
                "binding_id": "in1",
                "mappings": {
                  "x": 0,
                  "y": 1
                },
                "marks": [
                  "polygon"
                ]
              },
              {
                "binding_id": "in2",
                "mappings": {
                  "x": 0,
                  "y": 1
                },
                "marks": [
                  "polygon"
                ]
              },
              {
                "binding_id": "out0",
                "mappings": {
                  "x": 0,
                  "y": 1
                },
                "marks": [
                  "polygon"
                ]
              },
              {
                "binding_id": "out1",
                "mappings": {
                  "x": 0,
                  "y": 1
                },
                "marks": [
                  "polygon"
                ]
              },
              {
                "binding_id": "out2",
                "mappings": {
                  "x": 0,
                  "y": 1
                },
                "marks": [
                  "polygon"
                ]
              },
              {
                "binding_id": "labels",
                "marks": [
                  "text"
                ],
                "mappings": {
                  "x": 0,
                  "y": 1,
                  "text": 2
                }
              }
            ],
            "limits": {
              "x": [
                0,
                12
              ],
              "y": [
                -1,
                21
              ]
            },
            "container": {
              "frame_sides": {
                "top": false,
                "right": false,
                "bottom": false,
                "left": false
              }
            },
            "axis_layout": {
              "x": {
                "visible": false,
                "ticks_visible": false,
                "tick_labels_visible": false,
                "label_visible": false
              },
              "y": {
                "visible": false,
                "ticks_visible": false,
                "tick_labels_visible": false,
                "label_visible": false
              }
            }
          }
        ],
        "name": "Fig2b"
      },
      {
        "name": "Fig2c",
        "panel_size": "90x55",
        "samples": {
          "A": {
            "legend_label": "1 h",
            "category_label": "1",
            "color": "#222222",
            "bar_fill": "#222222"
          },
          "B": {
            "legend_label": "2 h",
            "category_label": "2",
            "color": "#3568C0",
            "bar_fill": "#3568C0"
          },
          "C": {
            "legend_label": "3 h",
            "category_label": "3",
            "color": "#2A9D8F",
            "bar_fill": "#2A9D8F"
          }
        },
        "bindings": {
          "a": {
            "source": "prepared/mixing/a.csv",
            "sample_id": "A"
          },
          "b": {
            "source": "prepared/mixing/b.csv",
            "sample_id": "B"
          },
          "stats": {
            "quantity": "Haze",
            "unit": "%",
            "order": [
              "A",
              "B",
              "C"
            ],
            "summary": {
              "source": "prepared/mixing/wide.csv",
              "sample_id": 0,
              "mean": 1,
              "sd": 2,
              "n": 3
            },
            "replicates": {
              "source": "prepared/mixing/raw.csv",
              "sample_id": 0,
              "specimen_id": 1,
              "value": 2
            }
          },
          "c": {
            "source": "prepared/mixing/c.csv",
            "sample_id": "C"
          }
        },
        "views": [
          {
            "id": "main",
            "layers": [
              {
                "binding_id": "a",
                "mappings": {
                  "a": 0,
                  "b": 1,
                  "c": 2
                },
                "marks": [
                  "line",
                  {
                    "type": "point",
                    "style": {
                      "marker_fill_color": "#ffffff"
                    }
                  }
                ]
              },
              {
                "binding_id": "b",
                "mappings": {
                  "a": 0,
                  "b": 1,
                  "c": 2
                },
                "marks": [
                  "line",
                  {
                    "type": "point",
                    "style": {
                      "marker_fill_color": "#ffffff"
                    }
                  }
                ]
              },
              {
                "binding_id": "c",
                "mappings": {
                  "a": 0,
                  "b": 1,
                  "c": 2
                },
                "marks": [
                  "line",
                  {
                    "type": "point",
                    "style": {
                      "marker_fill_color": "#ffffff"
                    }
                  }
                ]
              }
            ],
            "coordinate": {
              "kind": "ternary",
              "labels": [
                "P",
                "Q",
                "R"
              ]
            }
          },
          {
            "id": "bar",
            "rule_id": "categorical",
            "bindings": [
              "stats"
            ],
            "projection": {
              "error_color": "#222222"
            },
            "limits": {
              "y": [
                0,
                10
              ]
            },
            "ticks": {
              "y": [
                0,
                5,
                10
              ]
            },
            "placement": {
              "parent_view": "main",
              "anchor": "top-right",
              "size_mm": [
                25.5,
                17.4
              ],
              "margins_mm": [
                10,
                1.5,
                1.4,
                1.6
              ],
              "padding_mm": 1.5
            },
            "axis_layout": {
              "x": {
                "ticks_visible": false,
                "tick_labels_visible": false,
                "label_visible": false
              }
            },
            "container": {
              "background": "transparent",
              "frame_sides": {
                "top": false,
                "right": false,
                "bottom": true,
                "left": true
              }
            },
            "bar_panel_fraction": 0.19
          }
        ],
        "shared_legend": {
          "anchor_view": "main",
          "location": "top-left",
          "order": [
            "A",
            "B",
            "C"
          ]
        }
      },
      {
        "panel_size": "90x55",
        "grid": {
          "gap_x_mm": 0,
          "column_weights": [
            1.1,
            1
          ]
        },
        "assets": {
          "field": {
            "source": "prepared/texture/domains.png",
            "sha256": "b1edf678b8b39d8d137a7d3ff5a2f7c70446b27669d8f9a1dee843ea4c8f4e63",
            "provenance": "Simulated crossed polarizers. Central row 400 of the 800 by 800 field. A blank 116-pixel lower border carries the scale.",
            "calibration": {
              "units_per_pixel": 0.125,
              "unit": "µm",
              "evidence": "Simulated domain width 100 µm, 800 pixels."
            }
          }
        },
        "bindings": {
          "scan": {
            "source": "prepared/texture/section.csv",
            "x": 0,
            "y": 1
          }
        },
        "views": [
          {
            "id": "image",
            "kind": "media_view",
            "asset_id": "field",
            "scale_bar": {
              "length": 25,
              "unit": "µm",
              "at": [
                560,
                890
              ],
              "color": "#ffffff"
            }
          },
          {
            "id": "scan",
            "rule_id": "ordinary_xy",
            "bindings": [
              "scan"
            ],
            "marks": "line",
            "placement": {
              "row": 0,
              "column": 1
            },
            "limits": {
              "x": [
                -3,
                103
              ],
              "y": [
                0,
                265
              ]
            },
            "ticks": {
              "x": [
                0,
                50,
                100
              ],
              "y": [
                0,
                50,
                100,
                150,
                200,
                250
              ]
            }
          }
        ],
        "name": "Fig2d"
      },
      {
        "name": "Fig2e",
        "source": "prepared/co2.csv",
        "rule_id": "energy_pathway",
        "x": 0,
        "y": [
          2,
          3
        ],
        "kind_column": 1,
        "barriers": [
          {
            "series": "Cu (eV)",
            "from": "*COOH",
            "to": "TS1",
            "text": "ΔG‡ = 0.60 eV"
          }
        ],
        "panel_size": "90x55"
      },
      {
        "name": "Fig2f",
        "source": "prepared/energy.csv",
        "rule_id": "alluvial_flow",
        "panel_size": "90x55"
      },
      {
        "name": "Fig3a",
        "panel_size": "120x55",
        "bindings": {
          "tests": {
            "x_quantity": "Elongation",
            "x_unit": "%",
            "y_quantity": "Strength",
            "y_unit": "MPa",
            "color": 7,
            "size": 8,
            "x_summary": {
              "source": "prepared/mechanical.csv",
              "sample_id": 0,
              "mean": 1,
              "sd": 2,
              "n": 3
            },
            "x_replicates": {
              "source": "prepared/coupons.csv",
              "sample_id": 0,
              "specimen_id": 1,
              "value": 2
            },
            "y_summary": {
              "source": "prepared/mechanical.csv",
              "sample_id": 0,
              "mean": 4,
              "sd": 5,
              "n": 6
            },
            "y_replicates": {
              "source": "prepared/coupons.csv",
              "sample_id": 0,
              "specimen_id": 1,
              "value": 3
            }
          }
        },
        "views": [
          {
            "id": "main",
            "rule_id": "ordinary_xy",
            "bindings": [
              "tests"
            ],
            "marks": "point",
            "field_palette": "viridis",
            "size_range_pt": [
              3.3988233257996803,
              7.6
            ],
            "size_domain": [
              10,
              50
            ],
            "size_zero_based": false,
            "size_ticks": [
              10,
              30,
              50
            ],
            "axes": {
              "tick_direction": "in"
            }
          }
        ]
      },
      {
        "name": "Fig3b",
        "panel_size": "60x55",
        "rule_id": "ordinary_xy",
        "source": "prepared/cycles.csv",
        "x": 0,
        "y": 1,
        "marks": "line",
        "interpolation": "step-post",
        "area_fill": {
          "baseline": 0,
          "opacity": 0.18
        },
        "axes": {
          "tick_direction": "in",
          "grid_lines": true
        }
      },
      {
        "name": "Fig3c",
        "panel_size": "180x55",
        "bindings": {
          "scan": {
            "source": "prepared/spectral_family.csv",
            "x": 0,
            "y": 1,
            "parameter": 2
          }
        },
        "views": [
          {
            "id": "main",
            "rule_id": "ordinary_xy",
            "bindings": [
              "scan"
            ],
            "marks": "line",
            "field_palette": "plasma",
            "axes": {
              "tick_direction": "in"
            }
          },
          {
            "id": "detail",
            "zoom": {
              "view": "main",
              "x": [
                428,
                486
              ],
              "y": [
                1,
                22
              ],
              "callout": "corners"
            },
            "placement": {
              "parent_view": "main",
              "anchor": "top-left",
              "size_mm": [
                56,
                21
              ],
              "margins_mm": [
                8,
                1.5,
                2,
                6
              ]
            }
          }
        ]
      },
      {
        "name": "Fig3d",
        "source": "prepared/traces.csv",
        "rule_id": "ordinary_xy",
        "x": 2,
        "y": 3,
        "marks": "line",
        "panel_size": "180x112.5",
        "facet": {
          "rows": "Temperature",
          "cols": "Sample",
          "strip": "bar",
          "context_traces": true
        }
      }
    ],
    "title": "Composite Films · Nine synthetic panels",
    "paper": {
      "theme": "default",
      "samples": {
        "A": {
          "color": "#222222",
          "marker": "circle"
        },
        "B": {
          "color": "#3568C0",
          "marker": "square"
        },
        "C": {
          "color": "#2A9D8F",
          "marker": "triangle"
        },
        "D": {
          "color": "#D99A24",
          "marker": "diamond"
        }
      }
    }
  },
  {
    "op": "propose",
    "kind": "adjust",
    "edits": {
      "Fig1a": {
        "layer:bar:bars-*.bar.opacity": 0.45
      },
      "Fig2c": {
        "layer:bar:bars-*.bar.opacity": 0.45
      }
    }
  },
  {
    "op": "propose",
    "kind": "grid",
    "grid": [
      {
        "id": "Fig1",
        "title": "Composite films",
        "panels": [
          "Fig1a",
          "Fig1b",
          "Fig1c",
          "Fig1d",
          "Fig1e",
          "Fig1f",
          "Fig1g"
        ]
      },
      {
        "id": "Fig2",
        "title": "Spatial patterns",
        "panels": [
          "Fig2a",
          "Fig2b",
          "Fig2c",
          "Fig2d",
          "Fig2e",
          "Fig2f"
        ]
      },
      {
        "id": "Fig3",
        "title": "Property maps and response curves",
        "panels": [
          "Fig3a",
          "Fig3b",
          "Fig3c",
          "Fig3d"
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
        "col": 3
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
        "col": 2
      },
      {
        "kind": "panel",
        "panel": "Fig1e",
        "row": 1,
        "col": 4
      },
      {
        "kind": "panel",
        "panel": "Fig1f",
        "row": 2,
        "col": 0
      },
      {
        "kind": "panel",
        "panel": "Fig1g",
        "row": 2,
        "col": 3
      }
    ]
  },
  {
    "op": "propose",
    "kind": "compose",
    "group": "Fig2",
    "cells": [
      {
        "kind": "panel",
        "panel": "Fig2a",
        "row": 0,
        "col": 0
      },
      {
        "kind": "panel",
        "panel": "Fig2b",
        "row": 0,
        "col": 4
      },
      {
        "kind": "panel",
        "panel": "Fig2c",
        "row": 1,
        "col": 0
      },
      {
        "kind": "panel",
        "panel": "Fig2d",
        "row": 1,
        "col": 3
      },
      {
        "kind": "panel",
        "panel": "Fig2e",
        "row": 2,
        "col": 0
      },
      {
        "kind": "panel",
        "panel": "Fig2f",
        "row": 2,
        "col": 3
      }
    ]
  },
  {
    "op": "propose",
    "kind": "compose",
    "group": "Fig3",
    "cells": [
      {
        "kind": "panel",
        "panel": "Fig3a",
        "row": 0,
        "col": 0
      },
      {
        "kind": "panel",
        "panel": "Fig3b",
        "row": 0,
        "col": 4
      },
      {
        "kind": "panel",
        "panel": "Fig3c",
        "row": 1,
        "col": 0
      },
      {
        "kind": "panel",
        "panel": "Fig3d",
        "row": 2,
        "col": 0
      }
    ]
  }
];
