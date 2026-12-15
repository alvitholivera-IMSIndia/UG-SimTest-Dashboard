"""Builds demo_results.xlsx with MADE-UP students in the same layout as the UG tracker (two tabs).
Never put real student data in this repository."""
import random
import openpyxl

random.seed(11)
FIRST = ["Aarav", "Diya", "Kabir", "Ishita", "Vihaan", "Anaya", "Rohan", "Meera", "Arjun", "Sara", "Neel", "Tara", "Dev", "Riya", "Yash", "Kiara"]
LAST = ["Shah", "Iyer", "Khan", "Nair", "Gupta", "Rao", "Das", "Mehta", "Bose", "Singh", "Patil", "Joshi"]
CENTRES = ["Pune", "Indore", "Delhi", "Online", "Vashi"]
students = [(f"STU{1200000 + i:010d}", f"{random.choice(FIRST)} {random.choice(LAST)}", random.choice(CENTRES),
             random.choice(["IPM Indore 2027", "IPM BBA 2027", "IPM BBA Self Learning Program 2027", "#N/A"])) for i in range(1, 91)]

wb = openpyxl.Workbook()

# --- tab "IPMAT Indore": like the real tab (scores only, AIR given for some students only, no centre rank) ---
ws = wb.active; ws.title = "IPMAT Indore"
ws.append(["IMS PIN", "AIR Rank", "testId", "Name", "Branch", "Variant", "Total Score", "Overall Marks",
           "VA Score", "DILR Score", "QA Score", "GK Score", "LA Score", "SimTest Name", "Service Center Name"])
for n in range(1, 5):
    rows = []
    for pin, name, centre, var in students:
        if random.random() < 0.25:
            continue
        va, dilr, qa = (round(random.uniform(0.1, 0.9) * m) for m in (120, 120, 120))
        rows.append([pin, None, None, name, None, var, 360, va + dilr + qa, va, dilr, qa, None, None, f"SimIPMAT Indore {n}", centre])
    rows.sort(key=lambda r: -r[7])
    for i, r in enumerate(rows, 1):
        r[1] = i if i % 3 == 0 else None           # AIR only for some students
        ws.append(r)

# --- tab "Other SimTest": the IPM BBA tests, with questions attempted ---
ws2 = wb.create_sheet("Other SimTest")
ws2.append(["IMS PIN", "AIR Rank", "testId", "Name", "Branch", "Variant", "Total Score", "Overall Marks", "Overall Questions Attempted",
            "VA Score", "VA Questions Attempted", "QA Score", "QA Questions Attempted", "GK Score", "GK Questions Attempted",
            "SimTest Name", "Service Center Name", "Center Rank"])
for n in range(1, 4):
    rows = []
    for pin, name, centre, var in students:
        if random.random() < 0.3:
            continue
        va, qa, gk = (round(random.uniform(0.2, 0.95) * m) for m in (40, 40, 20))
        rows.append([pin, None, f"bba-{n}", name, None, var, 100, va + qa + gk, min(100, va + qa + gk + 9),
                     va, min(40, va + 3), qa, min(40, qa + 3), gk, min(20, gk + 3), f"SimIPM BBA {n}", centre, None])
    rows.sort(key=lambda r: -r[7])
    per = {}
    for i, r in enumerate(rows, 1):
        r[1] = i
        per[r[16]] = per.get(r[16], 0) + 1
        r[17] = per[r[16]]
        ws2.append(r)
wb.create_sheet("Sheet3")
wb.save("demo_results.xlsx")
print("rows:", ws.max_row - 1, "+", ws2.max_row - 1)
