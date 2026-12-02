"""
CareerConnect - FastAPI entry point.
Run with: uvicorn app:app --reload --port 5000
Interactive docs available at http://localhost:5000/docs
"""

#Importing a library used to load the contents of the .env file
from dotenv import load_dotenv
load_dotenv()  # reads .env before anything else imports database.py

#Standart imports for FAST API
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from database import Base, engine
from routers.auth import router as auth_router
from routers.resume import router as resume_router
from routers.profile import router as profile_router
from routers.job import router as job_router
from routers.application import router as application_router
from routers.job_search import router as job_search_router
from matching.router import router as matching_router
from routers.notification import router as notification_router
from routers.resume_feedback import router as resume_feedback_router
from routers.study_partner import router as study_partner_router
from routers.cover_letter import router as cover_letter_router
from routers.saved_jobs import router as saved_jobs_router

# Create all the tables from the database on startup
Base.metadata.create_all(bind=engine)


#Creates the FastAPI app
app = FastAPI(title="CareerConnect API")

# Allow the React dev server to call this API
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://localhost:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

#How every different routes gets integrated within
app.include_router(auth_router, prefix="/api", tags=["auth"])
app.include_router(resume_router, prefix="/api", tags=["resume"])
app.include_router(profile_router, prefix="/api", tags=["profile"])  # Sprint 2: /api/profile/me
app.include_router(job_router, prefix="/api", tags=["jobs"])
app.include_router(application_router, prefix="/api", tags=["applications"])
app.include_router(job_search_router, prefix="/api", tags=["jobs"])
app.include_router(matching_router, prefix="/api", tags=["matching"])
app.include_router(notification_router, prefix="/api", tags=["notifications"])  # Sprint 3: US-09
app.include_router(resume_feedback_router, prefix="/api", tags=["resume feedback"])  # Sprint 3: US-16
app.include_router(study_partner_router, prefix="/api", tags=["study partner"])
app.include_router(cover_letter_router, prefix="/api", tags=["cover letters"])  # Sprint 4: US-15
app.include_router(saved_jobs_router, prefix="/api", tags=["saved jobs"])  # US-10

@app.get("/api/health")
def health_check():
    return {"status": "ok"}