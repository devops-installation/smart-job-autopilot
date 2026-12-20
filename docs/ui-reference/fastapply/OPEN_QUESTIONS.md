# SJA-004 Open Design Decisions (Updated After Screenshot Inspection)

1. **Education Fields:** Screenshots show `SCHOOL`, `DEGREE`, `MAJOR`, `GPA`, `START DATE` (Month/Year), `END DATE` (Month/Year), `LOCATION`. Our SJA-004 prompt also specifies expanded fields (`Highest qualification`, `College/University`, `Education status`, `Score system`, `Graduation year`). Confirm we should include the expanded fields using the same card layout + Up/Down reorder arrows.
2. **7-Day Trial Enforcement:** Should `EXPIRED` trials block only automated job-application runs (recommended), or also block profile editing?
3. **Profile Photo & Showcase Video Storage:** Store in `backend/private_uploads/<candidate_id>/` via authorized download endpoint (same private pattern as resumes)?
4. **Landing / Trial / Extension Pages:** Not in the Drive screenshot folder — design them in the same clean sidebar/card SaaS aesthetic under Smart Job Autopilot branding.
5. **Existing `ProfileResumesPage.tsx`:** Keep as secondary tab or replace with the new 9-section unified Profile page?
6. **Note on Sample Values:** Prefilled FastApply values (e.g., `83%` completion, `INR`, `Remote`, example names/dates) will **never** be hardcoded into Smart Job Autopilot.
