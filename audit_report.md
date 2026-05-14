# Audit Report

- Total rows where `is_ballot_measure == True`: **1440**
- Unique (county, title) before filtering: **141**
- Statewide Constitutional rows dropped: **975** (1 unique)
- Title-based minutes/newspaper rows dropped: **128** (14 unique)
- Content-based minutes rows dropped (title looked generic, question was a minutes measure): **12** (6 unique)
- Final unique measures after all filters + dedupe: **64**

## Statewide measures dropped

- Constitutional Measure No. 1 relating to constitutional amendments be comprised of a single subject (975 rows)

## Title-filtered (minutes / official newspaper)

- **Billings**: Publication of School Minutes Billings County School District #1
- **Bottineau**: City of Willow City Minutes
- **Bottineau**: City of Souris Minutes
- **Bottineau**: City of Newburg Minutes
- **Bowman**: Publication of School Minutes
- **Burleigh**: Bismarck Public School Dist. 1 Measure No. 2 - School Board Minutes
- **Cass**: Publication of Minutes
- **Divide**: CITY MINUTES
- **Dunn**: South Heart School District Publication of Minutes Measure No. 1
- **Golden Valley**: Beach School District Publication of School Board Minutes
- **Grand Forks**: Grand Forks School Dist #1 Publication of Minutes
- **Mercer**: Publication of School Board Minutes
- **Nelson**: Publication of City Governing Minutes
- **Oliver**: Publication of School Board Minutes
- **Slope**: Publication of School Minutes
- **Stark**: City of Richardton Publication of Minutes Measure No. 1
- **Stark**: South Heart School District Publication of Minutes Measure No. 1

## Content-filtered (generic title, minutes question)

These are rows whose `contest_name` didn't trigger the title filter but whose question text is clearly a minutes-publication measure. Worth double-checking.

- **Hettinger**: Official City Newspaper
  - Question: Shall the city of Regent publish the minutes of its governing body in the official city newspaper for the next four years?
- **McHenry**: Surrey School District Measure 1
  - Question: Should the Surrey Public School District publish minutes in the Minot Daily News?
- **Mercer**: Stanton City Measure No. 1
  - Question: According to state law, once every four years each city must place on its ballot the question of whether or not the minutes of the governing body shall be published in its official city newspaper. If ...
- **Mountrail**: Ross City Measure No. 1
  - Question: Shall the city publish the minutes of its governing body in the official city newspaper for the next four years?
- **Ward**: Surrey School District Measure 1
  - Question: Should the Surrey Public School District publish minutes in the Minot Daily News?
- **Ward**: Donnybrook City Measure No. 1
  - Question: Shall the city publish the minutes of its governing body in the official city newspaper for the next four years?
- **Ward**: Douglas City Measure No. 1
  - Question: Should the City of Douglas publish the governing body meeting minutes in the official newspaper, The McLean County Independent, for the next four years?

## Strong match pairs (sanity-check these)

45 pairs. Low-score matches are listed first so you can spot-check for false positives.

- score=0.46 — MD: **Mandan City Measure No. 1** (Dickey County) ⇄ SOS: **One Percent (1%) Sales, Retail and Use Tax for Community Center** (Bottineau)
- score=0.46 — MD: **Stanton City Measure No. 1** (MERCER COUNTY) ⇄ SOS: **Sawyer City Measure No. 1** (Ward)
- score=0.49 — MD: **Surrey School District School District Measure No. 1** (None) ⇄ SOS: **Hettinger School District Measure No. 1** (Adams)
- score=0.71 — MD: **Pembina City Measure No. 2026-2** (Emmons County) ⇄ SOS: **City of Pembina Proposal to Allow Chickens To be Raised and Kept Within the City Limits of the City of Pembina** (Pembina)
- score=0.71 — MD: **Pembina City Measure No. 2026-1** (Emmons County) ⇄ SOS: **City of Pembina Proposal to Enact a Supplemental 1% Sales and Use Tax to Provide Funding for City Entities** (Pembina)
- score=0.72 — MD: **Springbrook City Measure No. 26P-01** (None) ⇄ SOS: **Reduction of Board Members (Aldermen) from 5 to 4** (Williams)
- score=0.78 — MD: **Hatton City Measure No. 2** (None) ⇄ SOS: **Amendment to Home Rule Charter to Remove Cap** (Traill)
- score=0.78 — MD: **Center/Stanton School District School District Measure No. 01** (MERCER COUNTY) ⇄ SOS: **School Building Fund Increase** (Mercer, Oliver)
- score=0.79 — MD: **Safety Plan Levy (sample ballot not yet available. Hand transcribed)** (Cass County) ⇄ SOS: **Safety Plan Levy** (Cass)
- score=0.79 — MD: **Infrastructure Sales Tax (sample ballot not yet available. Hand transcribed)** (Cass County) ⇄ SOS: **Infrastructure Sales Tax** (Cass)
- score=0.80 — MD: **Hatton City Measure No. 1** (None) ⇄ SOS: **Hatton Amendment to Home Rule Charter for Sales and Use Tax** (Traill)
- score=0.81 — MD: **Walhalla City Measure No. 1** (Emmons County) ⇄ SOS: **Property Tax Exemptions** (Pembina)
- score=0.81 — MD: **Crosby City Measure No. 3** (Divide County) ⇄ SOS: **Consider allowing chickens** (Divide)
- score=0.82 — MD: **County Measure No. 1** (Divide County) ⇄ SOS: **HOME RULE** (Divide)
- score=0.83 — MD: **Crosby City Measure No. 2** (Divide County) ⇄ SOS: **1% SALES TAX FOR ST LUKE'S HOSPITAL** (Divide)
- score=0.83 — MD: **Nesson Public School District \#2 Measure No. 2** (None) ⇄ SOS: **Nesson Public School District #2 Measure No.2** (Williams)
- score=0.84 — MD: **Rugby City Measure No. 1** (Emmons County) ⇄ SOS: **Public Recreation System** (Pierce)
- score=0.84 — MD: **LaMoure County EMS County Measure No. 1** (None) ⇄ SOS: **County Measure No. 1 Mill Levy Increase EMS** (LaMoure)
- score=0.85 — MD: **Rugby City Measure No. 2** (Emmons County) ⇄ SOS: **Heart of America Library** (Pierce)
- score=0.85 — MD: **Mandan City Measure No. 1** (MORTON COUNTY) ⇄ SOS: **.75% sales and use tax to fund Fire Station Construction and Improvement** (Morton)
- score=0.85 — MD: **Walhalla City Measure No. 2** (Emmons County) ⇄ SOS: **City Sales Tax Increase** (Pembina)
- score=0.86 — MD: **Glen Ullin City Measure No. 1** (MORTON COUNTY) ⇄ SOS: **Allow Chickens within the City of Glen Ullin** (Morton)
- score=0.86 — MD: **County Measure No. 1** (None) ⇄ SOS: **County Commission by district voted at-large** (Griggs)
- score=0.87 — MD: **Traill County Measure No. 1 \- Home Rule Charter** (None) ⇄ SOS: **Home Rule Charter** (Traill)
- score=0.87 — MD: **County Measure No. 1** (None) ⇄ SOS: **Increase of Sales Tax** (Hettinger)
- score=0.87 — MD: **Nesson Public School District \#2 Measure No. 1** (None) ⇄ SOS: **Nesson Public School District #2 Measure No.1** (Williams)
- score=0.88 — MD: **Northwood City Measure No. 1** (None) ⇄ SOS: **Northwood City Citywide Street Improvement Project** (Grand Forks)
- score=0.88 — MD: **Harvey City Measure No. 1** (None) ⇄ SOS: **Harvey Swimming Pool** (Wells)
- score=0.89 — MD: **Wells County Measure No. 1** (None) ⇄ SOS: **County Road & Bridge Fund** (Wells)
- score=0.91 — MD: **Minto City Measure No. 1 \- .5% SALES TAX INCREASE** (None) ⇄ SOS: **City of Minto .5% Sales Tax Increase** (Walsh)
- score=0.94 — MD: **Minot City Measure No. 1** (None) ⇄ SOS: **Minot City Measure No. 1** (Ward)
- score=0.94 — MD: **Wilton City Measure No. 1** (Burleigh County) ⇄ SOS: **Wilton Measure No. 1 - Sales Tax** (Burleigh)
- score=0.94 — MD: **Stanley City Measure No. 1** (MOUNTRAIL COUNTY) ⇄ SOS: **Stanley City Measure No. 1 City Sales & Use Tax** (Mountrail)
- score=0.95 — MD: **Bismarck Public School Dist. 1 Measure No. 1** (Burleigh County) ⇄ SOS: **Bismarck Public School Dist. 1 Measure No. 1 - School Board Bond** (Burleigh)
- score=0.96 — MD: **Minot School District School District Measure No. 1** (None) ⇄ SOS: **Minot School District Measure No 1** (Ward)
- score=0.96 — MD: **Surrey School District School District Measure No. 2** (None) ⇄ SOS: **Surrey School District Measure No. 2** (McHenry, Ward)
- score=0.97 — MD: **Emmons County Measure No. 1** (Emmons County) ⇄ SOS: **County Measure No.1** (Emmons)
- score=1.00 — MD: **Beulah City Measure No. 1** (MERCER COUNTY) ⇄ SOS: **Beulah City Measure No. 1** (Mercer)
- score=1.00 — MD: **Oakes School District \#41 School District Measure No. 1** (Dickey County) ⇄ SOS: **Oakes School District #41 School District Measure No. 1** (Dickey, LaMoure, Ransom, Sargent)
- score=1.00 — MD: **Bismarck Measure No. 1** (Burleigh County) ⇄ SOS: **Bismarck Measure No. 1** (Burleigh)
- score=1.00 — MD: **County Measure No. 1** (None) ⇄ SOS: **County Measure No. 1** (Grant)
- score=1.00 — MD: **Surrey City Measure No. 1** (None) ⇄ SOS: **Surrey City Measure No. 1** (Ward)
- score=1.00 — MD: **Burlington City Measure No. 3** (None) ⇄ SOS: **Burlington City Measure No. 3** (Ward)
- score=1.00 — MD: **Burlington City Measure No. 2** (None) ⇄ SOS: **Burlington City Measure No. 2** (Ward)
- score=1.00 — MD: **Burlington City Measure No. 1** (None) ⇄ SOS: **Burlington City Measure No. 1** (Ward)
