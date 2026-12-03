"""A single physical workbook for cross-family source revision tests."""
from openpyxl import Workbook


def write_workbook(path, samples=2, *, corrected=False):
    assert samples in (2, 8)
    book = Workbook()
    runs = book.active
    runs.title = "Runs"
    runs.append(["Frequency", "Modulus", "Reference"])
    runs.append(["Hz", "Pa", "Pa"])
    for row in [[0, 11, 19], [5, 5, 12], [5, None, 12], [10, 15, 8]]:
        runs.append(row)
    repeat = book.create_sheet("Repeat")
    repeat.append(["Sample", "Strength (MPa)"])
    for i in range(samples):
        for rep in (0, 2, 4):
            repeat.append([f"E{i:02}", 10 + i + rep])
    dma = book.create_sheet("DMA")
    dma.append([title for i in range(samples) for title in
                ("Temperature (K)", f"DMA {i:02} Storage Modulus (kPa)")])
    ir = book.create_sheet("IR")
    for pair in (("Wavenumber", "Transmittance"), ("cm^-1", "%")):
        ir.append(list(pair) * samples)
    ir.append([f"E{i:02}" for i in range(samples) for _ in range(2)])
    n = 17 if samples == 2 else 131
    for j in range(n):
        dma.append([v for i in range(samples) for v in
                    (273.15 + (j if j < 5 else j-1),
                     None if i == 0 and j == 4 else 0 if j == 0 else -3 if j == 1 else 500/(j+1)+i)])
        ir.append([v for i in range(samples) for v in
                   ((None, None) if i == 0 and j == n//2 else
                    (400 + j*3000/(n-1) + i*.25, 65+i+15*abs(j/n-.48)-(j%7)))])
    witness = book.create_sheet("Witness")
    witness.append(["Not plotted", 1])
    if corrected:
        for sheet, address, value in [(runs,"B3",23),(runs,"C3",31),(repeat,"B2",20),
                                      (dma,"B4",900),(ir,"B5",54),(witness,"B1",2)]:
            sheet[address] = value
    book.save(path)
    return path
