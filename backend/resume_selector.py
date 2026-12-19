from pathlib import Path

RESUMES_DIR = Path(__file__).resolve().parent.parent / "resumes"

ROLE_KEYWORDS = {
    "GCP": ["gcp", "google cloud", "gke", "cloud run", "bigquery", "cloud pub/sub", "anthos"],
    "Azure": ["azure", "aks", "azure devops", "arm template", "entra", "azure functions", "cosmos db"],
    "AWS": ["aws", "amazon web services", "eks", "ecs", "fargate", "cloudformation", "route53", "iam"],
    "DevOps": ["devops", "kubernetes", "terraform", "ci/cd", "jenkins", "argocd", "argo cd", "sre", "site reliability", "platform engineer"],
}

RESUME_FILES = {
    "GCP": "Shubham_Phanse_GCP_Resume.pdf",
    "Azure": "Shubham_Phanse_Azure_Resume.pdf",
    "AWS": "Shubham_Phanse_AWS_Resume.pdf",
    "DevOps": "Shubham_Phanse_DevOps_Resume.pdf",
}


def select_resume_for_jd(job_title: str, jd_text: str) -> dict:
    """Scores JD and job title keywords to pick the best PDF from /resumes/."""
    RESUMES_DIR.mkdir(parents=True, exist_ok=True)
    combined = f"{job_title} {job_title} {jd_text}".lower()  # Double-weight title

    scores = {}
    for track, kw_list in ROLE_KEYWORDS.items():
        scores[track] = sum(combined.count(kw) for kw in kw_list)

    best_track = max(scores, key=scores.get)
    if scores[best_track] == 0:
        best_track = "DevOps"

    chosen_file = RESUMES_DIR / RESUME_FILES[best_track]
    fallback_file = RESUMES_DIR / RESUME_FILES["DevOps"]

    final_path = chosen_file if chosen_file.exists() else fallback_file
    if not final_path.exists():
        return {
            "track": best_track,
            "filename": "",
            "selected_resume": "",
            "file_path": "",
            "exists": False,
            "status": "REVIEW_REQUIRED",
            "reason": "No matching resume PDF found on disk",
            "confidence": 0.0,
            "scores": scores,
        }
    total_hits = sum(scores.values())
    conf = round(min(0.98, 0.72 + 0.05 * scores.get(best_track, 0)), 2) if total_hits > 0 else 0.7
    return {
        "track": best_track,
        "filename": final_path.name,
        "selected_resume": final_path.name,
        "file_path": str(final_path),
        "exists": True,
        "status": "SELECTED",
        "reason": f"Matched {best_track} track (score={scores.get(best_track, 0)}) against JD and job title",
        "confidence": conf,
        "scores": scores,
    }
