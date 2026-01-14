from fastapi import FastAPI, UploadFile, File, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from starlette.middleware.sessions import SessionMiddleware
import os
import httpx
import chromadb
from chromadb.config import Settings
from typing import List, Optional
import asyncio
from collections import defaultdict
import logging
import secrets
from datetime import datetime
import uuid
import markdown2

# Logging Setup 
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("course-rag")

# Configuration 
# PERSONAS dictionary is now obsolete and replaced by dynamic persona loading.

OLLAMA_HOST = os.getenv("OLLAMA_HOST", "http://localhost:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "llama3.2")
EMBED_MODEL = os.getenv("EMBED_MODEL", "nomic-embed-text")

# --- Chat History Storage ---
HISTORY_DIR = "./chat_histories"
if not os.path.exists(HISTORY_DIR):
    os.makedirs(HISTORY_DIR)

# Data Models 
class ChatRequest(BaseModel):
    model: str = OLLAMA_MODEL
    prompt: str
    stream: bool = False
    persona: Optional[str] = None
    session_id: Optional[str] = None # User session
    chat_id: Optional[str] = None # Specific chat conversation
    use_rag: bool = False
    rag_top_k: int = 4
    course_id: Optional[int] = None

class HistoryItem(BaseModel):
    role: str
    content: str

class ChatSession(BaseModel):
    id: str
    course_id: int
    user_id: str
    title: str
    last_updated: str
    history: List[HistoryItem] = []

class PersonaConfig(BaseModel):
    name: str
    enabled: bool
    tone: str
    detail: int
    rules: str

class AllPersonaConfigs(BaseModel):
    configs: List[PersonaConfig]

# App Setup 
app = FastAPI(title="Course RAG API")

# Add session middleware
# IMPORTANT: The session key should be a composite of session_id and course_id
# to ensure chat histories are isolated per course.
app.add_middleware(SessionMiddleware, secret_key=os.getenv("SESSION_SECRET", secrets.token_hex(32)))

# Setup templates
templates = Jinja2Templates(directory="templates")

# Custom Jinja2 filter for Markdown
def markdown_to_html(text):
    return markdown2.markdown(text)

templates.env.filters['markdown_to_html'] = markdown_to_html

if not os.path.exists("static"):
    os.makedirs("static")
app.mount("/static", StaticFiles(directory="static"), name="static")

# ChromaDB Setup 
chroma_client = chromadb.Client(Settings(anonymized_telemetry=False, is_persistent=True, persist_directory="./chroma_db"))

# --- Chat History Management ---
def get_chat_filepath(chat_id: str) -> str:
    return os.path.join(HISTORY_DIR, f"{chat_id}.json")

def save_chat_session(session: ChatSession):
    """Saves a chat session to a JSON file."""
    session.last_updated = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S UTC")
    filepath = get_chat_filepath(session.id)
    with open(filepath, 'w') as f:
        json.dump(session.dict(), f, indent=2)

def load_chat_session(chat_id: str) -> Optional[ChatSession]:
    """Loads a chat session from a JSON file."""
    filepath = get_chat_filepath(chat_id)
    if os.path.exists(filepath):
        with open(filepath, 'r') as f:
            data = json.load(f)
            return ChatSession(**data)
    return None

def list_chat_sessions_for_course(course_id: int, user_id: str) -> List[dict]:
    """Lists all chat sessions for a given course and user."""
    histories = []
    for filename in os.listdir(HISTORY_DIR):
        if filename.endswith(".json"):
            filepath = os.path.join(HISTORY_DIR, filename)
            try:
                with open(filepath, 'r') as f:
                    data = json.load(f)
                    if data.get("course_id") == course_id and data.get("user_id") == user_id:
                        histories.append({
                            "id": data["id"],
                            "title": data.get("title", "Untitled Chat"),
                            "last_updated": data.get("last_updated")
                        })
            except (IOError, json.JSONDecodeError) as e:
                logger.error(f"Error reading chat history {filename}: {e}")
    histories.sort(key=lambda x: x.get("last_updated", ""), reverse=True)
    return histories

def delete_chat_session_file(chat_id: str, course_id: int, user_id: str):
    """Deletes a chat session file after verifying ownership."""
    session = load_chat_session(chat_id)
    if session and session.course_id == course_id and session.user_id == user_id:
        filepath = get_chat_filepath(chat_id)
        if os.path.exists(filepath):
            os.remove(filepath)
            return True
    return False

# Helper function to get course-specific collection
def get_course_collection(course_id: int):
    collection_name = f"course-{course_id}-rag"
    return chroma_client.get_or_create_collection(name=collection_name)

# Course objectives storage (simple file-based storage)
import json
OBJECTIVES_FILE = "./course_objectives.json"

def load_objectives():
    if os.path.exists(OBJECTIVES_FILE):
        with open(OBJECTIVES_FILE, 'r') as f:
            return json.load(f)
    return {}

def save_objectives(objectives):
    with open(OBJECTIVES_FILE, 'w') as f:
        json.dump(objectives, f, indent=2)

# Analytics Storage
ANALYTICS_FILE = "./analytics.json"

# Ethics Engine Storage
ETHICS_FILE = "./ethics_alerts.json"
MISUSE_PATTERNS = [
    "çözümü ver", "hazır cevap", "ben yaparım", "yap şunu",
    "sınav sorusu", "ödev çözümü", "cevap anahtarı",
    "solution", "answer key", "exam question", "homework help",
    "do my assignment", "solve this", "give me the answer"
]

def load_analytics():
    if os.path.exists(ANALYTICS_FILE):
        with open(ANALYTICS_FILE, 'r') as f:
            return json.load(f)
    return {
        "user_activity": [],
        "chat_analytics": [],
        "course_metrics": {},
        "system_metrics": {}
    }

def save_analytics(analytics):
    with open(ANALYTICS_FILE, 'w') as f:
        json.dump(analytics, f, indent=2)

def log_user_activity(user_email, action, metadata=None):
    """Log user activities like login, course access, etc."""
    analytics = load_analytics()
    activity = {
        "timestamp": datetime.utcnow().isoformat(),
        "user_email": user_email,
        "action": action,
        "metadata": metadata or {}
    }
    analytics["user_activity"].append(activity)
    # Keep only last 1000 activities
    analytics["user_activity"] = analytics["user_activity"][-1000:]
    save_analytics(analytics)

def log_chat_analytics(user_email, course_id, message_count, ai_response_time, persona_used):
    """Log chat interactions"""
    analytics = load_analytics()
    chat_data = {
        "timestamp": datetime.utcnow().isoformat(),
        "user_email": user_email,
        "course_id": course_id,
        "message_count": message_count,
        "ai_response_time": ai_response_time,
        "persona_used": persona_used
    }
    analytics["chat_analytics"].append(chat_data)
    # Keep only last 1000 chat sessions
    analytics["chat_analytics"] = analytics["chat_analytics"][-1000:]
    save_analytics(analytics)

def update_course_metrics(course_id, metric_type, value):
    """Update course-related metrics"""
    analytics = load_analytics()
    if str(course_id) not in analytics["course_metrics"]:
        analytics["course_metrics"][str(course_id)] = {
            "total_students": 0,
            "chat_sessions": 0,
            "documents_uploaded": 0,
            "total_questions": 0
        }
    analytics["course_metrics"][str(course_id)][metric_type] += value
    save_analytics(analytics)

# Ethics Engine Functions
def load_ethics_alerts():
    if os.path.exists(ETHICS_FILE):
        with open(ETHICS_FILE, 'r') as f:
            return json.load(f)
    return {"alerts": [], "flagged_users": {}}

def save_ethics_alerts(alerts):
    with open(ETHICS_FILE, 'w') as f:
        json.dump(alerts, f, indent=2)

def check_ethical_content(text):
    """Check if content contains unethical patterns"""
    text_lower = text.lower()
    risk_score = 0
    detected_patterns = []

    for pattern in MISUSE_PATTERNS:
        if pattern.lower() in text_lower:
            risk_score += 1
            detected_patterns.append(pattern)

    return {
        "risk_score": risk_score,
        "detected_patterns": detected_patterns,
        "is_flagged": risk_score >= 2,
        "severity": "high" if risk_score >= 3 else "medium" if risk_score >= 2 else "low"
    }

def log_ethics_alert(user_email, course_id, message, risk_analysis, action_taken):
    """Log ethics alerts for review"""
    alerts = load_ethics_alerts()
    alert = {
        "timestamp": datetime.utcnow().isoformat(),
        "user_email": user_email,
        "course_id": course_id,
        "message": message[:200] + "..." if len(message) > 200 else message,
        "risk_score": risk_analysis["risk_score"],
        "detected_patterns": risk_analysis["detected_patterns"],
        "severity": risk_analysis["severity"],
        "action_taken": action_taken,
        "reviewed": False
    }
    alerts["alerts"].append(alert)
    # Keep only last 500 alerts
    alerts["alerts"] = alerts["alerts"][-500:]

    # Track flagged users
    if risk_analysis["is_flagged"]:
        user_key = f"{course_id}:{user_email}"
        if user_key not in alerts["flagged_users"]:
            alerts["flagged_users"][user_key] = 0
        alerts["flagged_users"][user_key] += 1

    save_ethics_alerts(alerts)
    return alert

def filter_response_based_on_ethics(response, risk_analysis):
    """Modify response based on ethics analysis"""
    if risk_analysis["severity"] == "high":
        return "⚠️ Bu tür sorular akademik dürüstlük politikalarımıza aykırı olabilir. Lütfen kendi çalışmalarınızı yapın veya öğretim üyelerinizle iletişime geçin."
    elif risk_analysis["severity"] == "medium":
        return response + "\n\n💡 Hatırlatma: Akademik çalışmalarınızda dürüstlük çok önemlidir. Bu yanıt sadece öğrenme amaçlıdır."
    else:
        return response

def get_course_objectives(course_id: int):
    objectives = load_objectives()
    return objectives.get(str(course_id), "")

def set_course_objectives(course_id: int, text: str):
    objectives = load_objectives()
    objectives[str(course_id)] = text
    save_objectives(objectives)

# Persona Config Storage
PERSONA_CONFIG_FILE = "./persona_configs.json"

def load_persona_configs():
    if os.path.exists(PERSONA_CONFIG_FILE):
        with open(PERSONA_CONFIG_FILE, 'r') as f:
            return json.load(f)
    # Default configs
    return {
        "teacher": {"enabled": True, "tone": "Formal", "detail": 3, "rules": "Always provide a summary."},
        "mentor": {"enabled": True, "tone": "Supportive", "detail": 4, "rules": "Ask follow-up questions."},
        "coach": {"enabled": False, "tone": "Motivational", "detail": 2, "rules": "Focus on goals."}
    }

def save_persona_configs(configs):
    with open(PERSONA_CONFIG_FILE, 'w') as f:
        json.dump(configs, f, indent=2)

# Sample Courses Data
COURSES = [
    {
        "id": 1,
        "name": "Introduction to Machine Learning",
        "code": "CS 4301",
        "instructor": "Dr. Sarah Johnson",
        "students": 156,
        "progress": 75,
        "color": "bg-[#003366]",
        "modules": 12,
        "assignments": 8,
    },
    {
        "id": 2,
        "name": "Deep Learning & Neural Networks",
        "code": "CS 4302",
        "instructor": "Prof. Michael Chen",
        "students": 142,
        "progress": 60,
        "color": "bg-[#FF6B35]",
        "modules": 10,
        "assignments": 6,
    },
    {
        "id": 3,
        "name": "Natural Language Processing",
        "code": "CS 4303",
        "instructor": "Dr. Emily Rodriguez",
        "students": 128,
        "progress": 45,
        "color": "bg-[#005588]",
        "modules": 14,
        "assignments": 10,
    },
    {
        "id": 4,
        "name": "Computer Vision",
        "code": "CS 4304",
        "instructor": "Prof. David Kim",
        "students": 134,
        "progress": 80,
        "color": "bg-[#FF8C42]",
        "modules": 11,
        "assignments": 7,
    },
    {
        "id": 5,
        "name": "Reinforcement Learning",
        "code": "CS 4305",
        "instructor": "Dr. Amanda Lee",
        "students": 98,
        "progress": 30,
        "color": "bg-[#004477]",
        "modules": 13,
        "assignments": 9,
    },
    {
        "id": 6,
        "name": "AI Ethics & Society",
        "code": "CS 4306",
        "instructor": "Prof. James Wilson",
        "students": 201,
        "progress": 90,
        "color": "bg-[#FF9F55]",
        "modules": 8,
        "assignments": 5,
    },
]

# Helper Functions 
async def embed_texts(texts: List[str]) -> List[List[float]]:
    # Low concurrency to prevent Ollama from hanging
    concurrency = int(os.getenv("EMBED_CONCURRENCY", "2"))
    sem = asyncio.Semaphore(concurrency)
    
    async def embed_one(client, text, idx):
        async with sem:
            try:
                r = await client.post(
                    f"{OLLAMA_HOST}/api/embeddings",
                    json={"model": EMBED_MODEL, "prompt": text[:1500]},
                    timeout=120.0
                )
                r.raise_for_status()
                return r.json().get("embedding", [])
            except Exception as e:
                logger.error(f"Embed error chunk {idx}: {e}")
                return []

    async with httpx.AsyncClient(timeout=120.0) as client:
        tasks = [embed_one(client, t, i) for i, t in enumerate(texts)]
        return await asyncio.gather(*tasks)

# Web Endpoints

@app.get("/", response_class=HTMLResponse)
async def root(request: Request):
    if request.session.get("user"):
        return RedirectResponse(url="/dashboard", status_code=302)
    return templates.TemplateResponse("login.html", {"request": request})

# Demo kullanıcıları
DEMO_USERS = {
    "student@kaia.edu": {"password": "student123", "type": "student", "name": "Ahmet Öğrenci"},
    "instructor@kaia.edu": {"password": "instructor123", "type": "instructor", "name": "Dr. Ayşe Öğretmen"},
    "admin@kaia.edu": {"password": "admin123", "type": "admin", "name": "Prof. Mehmet Yönetici"}
}

@app.post("/login")
async def login(request: Request, email: str = Form(...), password: str = Form(...)):
    # Demo authentication - sadece demo için basit kontrol
    user = DEMO_USERS.get(email)

    if not user or user["password"] != password:
        # Login sayfasına hata ile geri dön
        return templates.TemplateResponse("login.html", {
            "request": request,
            "error": "Geçersiz email veya şifre. Demo hesaplarını kullanın."
        })

    # Başarılı giriş - Analytics log
    request.session["user"] = {
        "email": email,
        "type": user["type"],
        "name": user["name"]
    }
    request.session["session_id"] = secrets.token_hex(8)

    # Log login activity
    log_user_activity(email, "login", {"user_type": user["type"]})

    return RedirectResponse(url="/dashboard", status_code=302)

@app.post("/logout")
async def logout(request: Request):
    request.session.clear()
    return RedirectResponse(url="/", status_code=302)

@app.get("/dashboard", response_class=HTMLResponse)
async def dashboard(request: Request):
    if not request.session.get("user"):
        return RedirectResponse(url="/", status_code=302)
    return templates.TemplateResponse("dashboard.html", {"request": request, "active_tab": "dashboard"})

@app.get("/courses", response_class=HTMLResponse)
async def courses(request: Request):
    if not request.session.get("user"):
        return RedirectResponse(url="/", status_code=302)
    return templates.TemplateResponse("courses.html", {"request": request, "active_tab": "courses", "courses": COURSES})

@app.get("/course/{course_id}/chatbot", response_class=HTMLResponse)
async def course_chatbot(request: Request, course_id: int):
    if not request.session.get("user"):
        return RedirectResponse(url="/", status_code=302)
    
    course = next((c for c in COURSES if c["id"] == course_id), None)
    if not course:
        return RedirectResponse(url="/courses", status_code=302)
    
    user = request.session.get("user", {})
    user_id = user.get("email", "anonymous")
    user_type = user.get("type", "student")
    
    # Instructors get a temporary, non-persistent chat session
    if user_type == 'instructor':
        chat_id = "instructor_temp_session"
        # We don't save or load history for instructors, so we just redirect to a placeholder chat
        return RedirectResponse(url=f"/course/{course_id}/chat/{chat_id}", status_code=303)

    # Create a new chat session for students
    chat_id = str(uuid.uuid4())
    new_session = ChatSession(
        id=chat_id,
        course_id=course_id,
        user_id=user_id,
        title="New Chat Session",
        last_updated=datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S UTC")
    )
    save_chat_session(new_session)

    # Redirect to the new chat session's URL
    return RedirectResponse(url=f"/course/{course_id}/chat/{chat_id}", status_code=303)

@app.get("/course/{course_id}/chat/{chat_id}", response_class=HTMLResponse)
async def course_chatbot_history(request: Request, course_id: int, chat_id: str):
    if not request.session.get("user"):
        return RedirectResponse(url="/", status_code=302)

    course = next((c for c in COURSES if c["id"] == course_id), None)
    if not course:
        return RedirectResponse(url="/courses", status_code=302)

    user = request.session.get("user", {})
    user_id = user.get("email", "anonymous")
    user_type = user.get("type", "student")

    # Handle instructor's temporary chat
    if user_type == 'instructor' and chat_id == 'instructor_temp_session':
        return templates.TemplateResponse("chatbot.html", {
            "request": request, "course": course, "user_type": user_type,
            "chat_id": "instructor_temp_session", "chat_history": [],
            "session_id": "instructor", "doc_count": get_course_collection(course_id).count(),
            "course_id": course_id, "objectives": get_course_objectives(course_id),
            "persona_configs": load_persona_configs()
        })

    chat_session = load_chat_session(chat_id)
    # Security check: ensure the user owns this chat or is an instructor (who can't see history anyway)
    if not chat_session or (user_type != 'instructor' and chat_session.user_id != user_id):
        return RedirectResponse(url="/courses", status_code=302)

    collection = get_course_collection(course_id)
    doc_count = collection.count()
    objectives = get_course_objectives(course_id)
    persona_configs = load_persona_configs()

    return templates.TemplateResponse("chatbot.html", {
        "request": request,
        "course": course,
        "session_id": user_id, # Legacy, might be removable later
        "chat_id": chat_id,
        "chat_history": chat_session.history if user_type != 'instructor' else [],
        "user_type": user_type,
        "doc_count": doc_count,
        "course_id": course_id,
        "objectives": objectives,
        "persona_configs": persona_configs
    })

@app.get("/course/{course_id}/history", response_class=HTMLResponse)
async def list_chats_for_course(request: Request, course_id: int):
    if not request.session.get("user"):
        return RedirectResponse(url="/", status_code=302)

    course = next((c for c in COURSES if c["id"] == course_id), None)
    if not course:
        return RedirectResponse(url="/courses", status_code=302)
    
    user = request.session.get("user", {})
    user_id = user.get("email", "anonymous")
    user_type = user.get("type", "student")

    # Instructors do not have a chat history page
    if user_type == 'instructor':
        histories = []
    else:
        histories = list_chat_sessions_for_course(course_id, user_id)

    return templates.TemplateResponse("chat_history.html", {
        "request": request,
        "course": course,
        "histories": histories,
        "user_type": user_type
    })

@app.delete("/course/{course_id}/chat/{chat_id}")
async def delete_chat_endpoint(request: Request, course_id: int, chat_id: str):
    user = request.session.get("user")
    if not user:
        return RedirectResponse(url="/", status_code=302)
    
    user_id = user.get("email", "anonymous")
    
    if delete_chat_session_file(chat_id, course_id, user_id):
        return {"success": True}
    else:
        return {"error": "Chat not found or permission denied"}, 404


@app.get("/calendar", response_class=HTMLResponse)
async def calendar(request: Request):
    if not request.session.get("user"):
        return RedirectResponse(url="/", status_code=302)
    return templates.TemplateResponse("calendar.html", {"request": request, "active_tab": "calendar"})

@app.get("/assignments", response_class=HTMLResponse)
async def assignments(request: Request):
    if not request.session.get("user"):
        return RedirectResponse(url="/", status_code=302)
    return templates.TemplateResponse("assignments.html", {"request": request, "active_tab": "assignments"})

@app.get("/grades", response_class=HTMLResponse)
async def grades(request: Request):
    if not request.session.get("user"):
        return RedirectResponse(url="/", status_code=302)
    return templates.TemplateResponse("grades.html", {"request": request, "active_tab": "grades"})

@app.get("/student/progress", response_class=HTMLResponse)
async def student_progress(request: Request):
    if not request.session.get("user"):
        return RedirectResponse(url="/", status_code=302)

    user_type = request.session.get("user", {}).get("type")
    if user_type != "student":
        return RedirectResponse(url="/dashboard", status_code=302)

    user_email = request.session.get("user", {}).get("email")
    progress_data = get_student_progress(user_email)

    # Calculate some derived metrics
    total_courses = len(progress_data.get("courses", {}))
    total_questions = progress_data.get("total_questions_asked", 0)
    total_sessions = progress_data.get("total_chat_sessions", 0)

    # Get recent topics
    recent_topics = []
    for course_data in progress_data.get("courses", {}).values():
        recent_topics.extend(course_data.get("topics_covered", []))

    return templates.TemplateResponse("student_progress.html", {
        "request": request,
        "active_tab": "progress",
        "progress": progress_data,
        "total_courses": total_courses,
        "total_questions": total_questions,
        "total_sessions": total_sessions,
        "recent_topics": list(set(recent_topics))[:10]  # Unique recent topics
    })

@app.get("/analytics", response_class=HTMLResponse)
async def analytics(request: Request):
    if not request.session.get("user"):
        return RedirectResponse(url="/", status_code=302)

    user_type = request.session.get("user", {}).get("type")
    if user_type not in ["instructor", "admin"]:
        return RedirectResponse(url="/dashboard", status_code=302)

    analytics_data = load_analytics()

    # Process analytics data for display
    user_activity = analytics_data.get("user_activity", [])
    chat_analytics = analytics_data.get("chat_analytics", [])
    course_metrics = analytics_data.get("course_metrics", {})

    # Calculate summary statistics
    total_logins = len([a for a in user_activity if a["action"] == "login"])
    total_chat_sessions = len(chat_analytics)
    active_users = len(set([a["user_email"] for a in user_activity]))

    # Recent activity (last 24 hours)
    from datetime import datetime, timedelta
    yesterday = datetime.utcnow() - timedelta(days=1)
    recent_activity = [a for a in user_activity if datetime.fromisoformat(a["timestamp"]) > yesterday]

    return templates.TemplateResponse("analytics.html", {
            "request": request,
            "active_tab": "analytics",
            "analytics": {
                "total_logins": total_logins,
                "total_chat_sessions": total_chat_sessions,
                "active_users": active_users,
                "recent_activity_count": len(recent_activity),
                "user_activity": user_activity[-10:],  # Last 10 activities
                "chat_analytics": chat_analytics[-10:],  # Last 10 chat sessions
                "course_metrics": course_metrics
            }
        })

@app.get("/admin", response_class=HTMLResponse)
async def admin_panel(request: Request):
    if not request.session.get("user"):
        return RedirectResponse(url="/", status_code=302)

    user_type = request.session.get("user", {}).get("type")
    if user_type not in ["instructor", "admin"]:
        return RedirectResponse(url="/dashboard", status_code=302)

    # For demo purposes, instructor can access admin panel
    # In real system, this would check for admin role

    # Load admin data
    analytics_data = load_analytics()
    ethics_alerts = load_ethics_alerts()

    # Mock user management data (in real system this would come from database)
    mock_users = [
        {"email": "student@kaia.edu", "type": "student", "name": "Ahmet Öğrenci", "status": "active"},
        {"email": "instructor@kaia.edu", "type": "instructor", "name": "Dr. Ayşe Öğretmen", "status": "active"},
        {"email": "admin@kaia.edu", "type": "admin", "name": "Prof. Mehmet Yönetici", "status": "active"},
    ]

    return templates.TemplateResponse("admin_panel.html", {
        "request": request,
        "active_tab": "admin",
        "users": mock_users,
        "ethics_alerts": ethics_alerts.get("alerts", [])[-10:],  # Last 10 alerts
        "system_stats": {
            "total_users": len(mock_users),
            "active_users": len([u for u in mock_users if u["status"] == "active"]),
            "ethics_alerts_count": len(ethics_alerts.get("alerts", [])),
            "unreviewed_alerts": len([a for a in ethics_alerts.get("alerts", []) if not a.get("reviewed", False)])
        }
    })

@app.post("/admin/user/{action}")
async def admin_user_action(request: Request, action: str, user_email: str = Form(...)):
    if not request.session.get("user"):
        return {"error": "No session"}

    user_type = request.session.get("user", {}).get("type")
    if user_type not in ["instructor", "admin"]:
        return {"error": "Unauthorized"}

    # Mock user actions (in real system this would modify database)
    if action == "deactivate":
        # In real system: update user status in database
        return {"success": True, "message": f"User {user_email} deactivated"}
    elif action == "activate":
        return {"success": True, "message": f"User {user_email} activated"}
    elif action == "delete":
        return {"success": True, "message": f"User {user_email} deleted"}

    return {"error": "Invalid action"}

@app.post("/admin/alert/{alert_id}/review")
async def review_ethics_alert(request: Request, alert_id: int):
    if not request.session.get("user"):
        return {"error": "No session"}

    user_type = request.session.get("user", {}).get("type")
    if user_type not in ["instructor", "admin"]:
        return {"error": "Unauthorized"}

    alerts = load_ethics_alerts()
    if alert_id < len(alerts["alerts"]):
        alerts["alerts"][alert_id]["reviewed"] = True
        save_ethics_alerts(alerts)
        return {"success": True}

    return {"error": "Alert not found"}

@app.get("/analytics/export")
async def export_analytics(request: Request):
    """Export analytics data as JSON"""
    if not request.session.get("user") or request.session.get("user", {}).get("type") != "instructor":
        return {"error": "Unauthorized"}

    analytics_data = load_analytics()

    # Add export timestamp
    analytics_data["export_timestamp"] = datetime.utcnow().isoformat()
    analytics_data["exported_by"] = request.session.get("user", {}).get("email")

    from fastapi.responses import JSONResponse
    return JSONResponse(content=analytics_data)

@app.get("/persona-config", response_class=HTMLResponse)
async def persona_config(request: Request):
    if not request.session.get("user"):
        return RedirectResponse(url="/", status_code=302)

    user_type = request.session.get("user", {}).get("type")
    if user_type not in ["instructor", "admin"]:
        return RedirectResponse(url="/dashboard", status_code=302)
    
    configs = load_persona_configs()
    return templates.TemplateResponse("persona_config.html", {
        "request": request, 
        "active_tab": "persona-config",
        "configs": configs
    })

@app.post("/persona-config")
async def save_persona_config_endpoint(request: Request, payload: AllPersonaConfigs):
    if not request.session.get("user") or request.session.get("user", {}).get("type") != "instructor":
        return {"error": "Unauthorized"}
    
    new_configs = {config.name.lower(): config.dict(exclude={'name'}) for config in payload.configs}
    save_persona_configs(new_configs)
    return {"success": True}

@app.get("/course/{course_id}/documents", response_class=HTMLResponse)
async def course_documents(request: Request, course_id: int):
    if not request.session.get("user"):
        return RedirectResponse(url="/", status_code=302)
    
    course = next((c for c in COURSES if c["id"] == course_id), None)
    if not course:
        return RedirectResponse(url="/courses", status_code=302)
    
    user_type = request.session.get("user", {}).get("type", "student")
    
    # Get documents metadata
    collection = get_course_collection(course_id)
    try:
        results = collection.get()
        documents_meta = []
        seen_sources = set()
        
        for metadata in results.get("metadatas", []):
            source = metadata.get("source", "Unknown")
            if source not in seen_sources:
                seen_sources.add(source)
                documents_meta.append({
                    "name": source,
                    "chunks": sum(1 for m in results.get("metadatas", []) if m.get("source") == source)
                })
    except:
        documents_meta = []
    
    return templates.TemplateResponse("documents.html", {
        "request": request,
        "course": course,
        "user_type": user_type,
        "documents": documents_meta
    })

@app.get("/course/{course_id}/materials")
async def get_course_materials(course_id: int):
    """API endpoint to get course materials as JSON"""
    try:
        collection = get_course_collection(course_id)
        results = collection.get()
        documents_meta = []
        seen_sources = set()
        
        for metadata in results.get("metadatas", []):
            source = metadata.get("source", "Unknown")
            if source not in seen_sources:
                seen_sources.add(source)
                documents_meta.append({
                    "name": source,
                    "chunks": sum(1 for m in results.get("metadatas", []) if m.get("source") == source)
                })
        
        return {"documents": documents_meta}
    except:
        return {"documents": []}

@app.get("/course/{course_id}/document/{document_name}")
async def get_document_content(course_id: int, document_name: str):
    """Get the full content of a document"""
    try:
        collection = get_course_collection(course_id)
        results = collection.get()
        
        # Collect all chunks for this document
        chunks = []
        for i, metadata in enumerate(results.get("metadatas", [])):
            if metadata.get("source") == document_name:
                chunks.append({
                    "chunk_id": metadata.get("chunk", 0),
                    "content": results.get("documents", [])[i]
                })
        
        # Sort by chunk ID
        chunks.sort(key=lambda x: x["chunk_id"])
        full_content = "\n".join([c["content"] for c in chunks])
        
        return {"name": document_name, "content": full_content}
    except Exception as e:
        return {"error": str(e)}

@app.get("/course/{course_id}/objectives")
async def get_objectives(course_id: int):
    """Get course objectives"""
    return {"objectives": get_course_objectives(course_id)}

@app.post("/course/{course_id}/objectives")
async def update_objectives(request: Request, course_id: int, objectives: str = Form(...)):
    """Update course objectives (instructor only)"""
    user_type = request.session.get("user", {}).get("type", "student")
    if user_type != "instructor":
        return {"error": "Only instructors can update objectives"}

    set_course_objectives(course_id, objectives)

    # Log this activity
    user_email = request.session.get("user", {}).get("email")
    log_user_activity(user_email, "objectives_updated", {"course_id": course_id})

    return {"success": True, "objectives": objectives}

@app.get("/course/{course_id}/objectives/ui")
async def course_objectives_ui(request: Request, course_id: int):
    """Objectives management UI for instructors and admins"""
    if not request.session.get("user"):
        return RedirectResponse(url="/", status_code=302)

    user_type = request.session.get("user", {}).get("type")
    if user_type not in ["instructor", "admin"]:
        return RedirectResponse(url="/dashboard", status_code=302)

    course = next((c for c in COURSES if c["id"] == course_id), None)
    if not course:
        return RedirectResponse(url="/courses", status_code=302)

    objectives = get_course_objectives(course_id)

    return templates.TemplateResponse("course_objectives.html", {
        "request": request,
        "course": course,
        "objectives": objectives,
        "active_tab": "courses"
    })

@app.get("/demo")
async def demo():
    return FileResponse("static/index.html")

# API Endpoints

@app.get("/health")
async def health():
    return {"status": "ok", "ollama": OLLAMA_HOST}

@app.post("/chat")
async def chat(req: ChatRequest):
    async with httpx.AsyncClient(timeout=180.0) as client:
        rag_contexts = []
        rag_sources = []
        
        # 1. RAG Retrieval (course-specific)
        if req.use_rag:
            logger.info("Embedding prompt for RAG...")
            query_vecs = await embed_texts([req.prompt])
            if query_vecs and query_vecs[0]:
                # Use course_id from request
                if req.course_id:
                    collection = get_course_collection(req.course_id)
                else:
                    collection = chroma_client.get_or_create_collection(name="course-rag")
                
                try:
                    results = collection.query(query_embeddings=query_vecs, n_results=req.rag_top_k)
                    rag_contexts = results.get("documents", [[]])[0]
                    rag_sources = results.get("metadatas", [[]])[0]
                except Exception as e:
                    logger.error(f"RAG query error: {e}")
                    rag_contexts = []
                    rag_sources = []

        # Ethics Check - Before processing
        ethics_analysis = check_ethical_content(req.prompt)
        if ethics_analysis["is_flagged"]:
            log_ethics_alert(
                user_email=req.session_id,
                course_id=req.course_id,
                message=req.prompt,
                risk_analysis=ethics_analysis,
                action_taken="response_filtered"
            )

        # 2. Construct Prompt
        context_block = "\n\n".join([f"[Source {i}] {c}" for i, c in enumerate(rag_contexts, start=1)]) if rag_contexts else ""
        
        # Get course objectives if course_id is provided
        objectives_block = ""
        if req.course_id:
            objectives = get_course_objectives(req.course_id)
            if objectives:
                objectives_block = f"\n\nCourse Objectives:\n{objectives}"
        
        messages = []
        
        # --- Dynamic Persona System Message ---
        sys_msg_content = ""
        if req.persona and req.persona != "default":
            all_configs = load_persona_configs()
            persona_config = all_configs.get(req.persona.lower())
            if persona_config and persona_config.get("enabled"):
                tone_map = {
                    "Formal": "You are a formal and academic AI assistant.",
                    "Supportive": "You are a supportive and encouraging AI mentor.",
                    "Direct": "You are a direct and to-the-point AI assistant.",
                    "Socratic": "You are an AI assistant that answers questions with more questions, in the Socratic style, to stimulate critical thinking."
                }
                detail_map = {
                    1: "Provide a very brief, one-sentence summary.",
                    2: "Give a concise, high-level overview.",
                    3: "Explain the topic with moderate detail.",
                    4: "Provide a detailed, comprehensive explanation.",
                    5: "Offer an in-depth, expert-level explanation with nuances and examples."
                }
                
                sys_msg_content += tone_map.get(persona_config.get("tone", "Supportive"), "You are a helpful AI assistant.")
                sys_msg_content += f" {detail_map.get(persona_config.get('detail', 3), '')}"
                if persona_config.get("rules"):
                    sys_msg_content += f"\n\nFollow these rules strictly:\n{persona_config['rules']}"
        
        if not sys_msg_content:
             sys_msg_content = "You are a helpful AI assistant." # Default fallback
        # --- End Dynamic Persona ---

        if sys_msg_content or context_block or objectives_block:
            content = sys_msg_content
            if objectives_block:
                content += objectives_block
            if context_block:
                content += f"\n\nCourse Materials:\n{context_block}\nCite sources as [Source #]."
            messages.append({"role": "system", "content": content})

        # Load history from file if chat_id is provided
        if req.chat_id:
            chat_session = load_chat_session(req.chat_id)
            if chat_session:
                for h in chat_session.history:
                    messages.append({"role": h.role, "content": h.content})

        messages.append({"role": "user", "content": req.prompt})

        # 3. Chat Generation
        try:
            resp = await client.post(f"{OLLAMA_HOST}/api/chat", json={
                "model": req.model,
                "messages": messages,
                "stream": False,
                "options": {"num_ctx": 4096}
            })
            resp.raise_for_status()
            answer = resp.json().get("message", {}).get("content", "")
        except Exception as e:
            return {"response": f"Error: {str(e)}", "sources": []}

        # Ethics filtering on response
        if ethics_analysis["is_flagged"]:
            answer = filter_response_based_on_ethics(answer, ethics_analysis)

        # 4. Save History to file (only for students)
        if req.chat_id and req.chat_id != "instructor_temp_session":
            chat_session = load_chat_session(req.chat_id)
            if chat_session:
                # Generate a title from the first user message if it's a new chat
                if not chat_session.history:
                    try:
                        title_messages = [
                            {"role": "system", "content": "You are an expert at creating short, concise titles (3-5 words) for a chat conversation based on the user's first message. Do not add quotes. Do not add any other text. Just the title."},
                            {"role": "user", "content": req.prompt}
                        ]
                        title_resp = await client.post(f"{OLLAMA_HOST}/api/chat", json={
                            "model": req.model, "messages": title_messages, "stream": False
                        })
                        title_resp.raise_for_status()
                        chat_session.title = title_resp.json().get("message", {}).get("content", "Untitled Chat").strip().replace('"', '')
                    except Exception as e:
                        logger.error(f"Could not generate title: {e}")
                        chat_session.title = "Chat about " + req.prompt[:20]

                chat_session.history.append(HistoryItem(role="user", content=req.prompt))
                chat_session.history.append(HistoryItem(role="assistant", content=answer))
                save_chat_session(chat_session)

        # Log chat analytics and progress
        if req.chat_id and req.chat_id != "instructor_temp_session":
            import time
            start_time = time.time()
            # Calculate response time (approximate)
            response_time = time.time() - start_time

            # Extract topic from question (simple keyword extraction)
            topic_keywords = ["machine learning", "neural network", "deep learning", "statistics", "algorithm"]
            detected_topic = None
            for keyword in topic_keywords:
                if keyword.lower() in req.prompt.lower():
                    detected_topic = keyword.title()
                    break

            log_chat_analytics(
                user_email=req.session_id,  # This is actually user_id in chat context
                course_id=req.course_id or 0,
                message_count=len(chat_session.history) if req.chat_id else 1,
                ai_response_time=response_time,
                persona_used=req.persona or "default"
            )

            # Update student progress
            update_student_progress(
                user_email=req.session_id,
                course_id=req.course_id or 0,
                action="chat_message",
                metadata={"topic": detected_topic}
            )

        return {"response": answer, "sources": rag_sources}

@app.get("/history/{course_id}/{session_id}")
async def get_history(course_id: int, session_id: str):
    """Gets chat history for a specific course and session."""
    # This endpoint is now legacy and can be removed or updated.
    # For now, it does nothing.
    return {"history": []}

@app.post("/course/{course_id}/ingest")
async def ingest_course_documents(request: Request, course_id: int, files: List[UploadFile] = File(...)):
    try:
        user = request.session.get("user", {})
        user_email = user.get("email", "anonymous")

        docs, metadatas, ids = [], [], []

        for f in files:
            raw = await f.read()
            content = raw.decode("utf-8", errors="ignore")
            chunks = [content[i:i+1000] for i in range(0, len(content), 1000)]

            for idx, ch in enumerate(chunks):
                if len(ch.strip()) > 10:
                    docs.append(ch)
                    metadatas.append({"source": f.filename, "chunk": idx})
                    ids.append(f"{course_id}-{f.filename}-{idx}")

        if not docs:
            return {"ingested": 0}

        logger.info(f"Ingesting {len(docs)} chunks for course {course_id}...")
        vectors = await embed_texts(docs)

        # Filter failed embeddings
        valid = [(d, m, i, v) for d, m, i, v in zip(docs, metadatas, ids, vectors) if v]

        if valid:
            collection = get_course_collection(course_id)
            collection.add(
                documents=[x[0] for x in valid],
                metadatas=[x[1] for x in valid],
                ids=[x[2] for x in valid],
                embeddings=[x[3] for x in valid]
            )

            # Log document upload analytics
            log_user_activity(user_email, "document_upload", {
                "course_id": course_id,
                "files_count": len(files),
                "chunks_ingested": len(valid)
            })
            update_course_metrics(course_id, "documents_uploaded", len(files))

        return {"ingested": len(valid), "skipped": len(docs) - len(valid)}
    except Exception as e:
        logger.error(f"Error ingesting documents: {e}")
        return {"error": str(e)}

# Student Progress Tracking
PROGRESS_FILE = "./student_progress.json"

def load_student_progress():
    if os.path.exists(PROGRESS_FILE):
        with open(PROGRESS_FILE, 'r') as f:
            return json.load(f)
    return {}

def save_student_progress(progress):
    with open(PROGRESS_FILE, 'w') as f:
        json.dump(progress, f, indent=2)

def update_student_progress(user_email, course_id, action, metadata=None):
    """Update student progress for tracking"""
    progress = load_student_progress()
    user_key = user_email

    if user_key not in progress:
        progress[user_key] = {
            "courses": {},
            "total_questions_asked": 0,
            "total_chat_sessions": 0,
            "last_activity": None,
            "achievements": []
        }

    if str(course_id) not in progress[user_key]["courses"]:
        progress[user_key]["courses"][str(course_id)] = {
            "questions_asked": 0,
            "chat_sessions": 0,
            "topics_covered": [],
            "last_accessed": None
        }

    # Update based on action
    if action == "chat_message":
        progress[user_key]["courses"][str(course_id)]["questions_asked"] += 1
        progress[user_key]["total_questions_asked"] += 1
    elif action == "chat_session_start":
        progress[user_key]["courses"][str(course_id)]["chat_sessions"] += 1
        progress[user_key]["total_chat_sessions"] += 1

    progress[user_key]["courses"][str(course_id)]["last_accessed"] = datetime.utcnow().isoformat()
    progress[user_key]["last_activity"] = datetime.utcnow().isoformat()

    # Add topic if provided
    if metadata and "topic" in metadata:
        topic = metadata["topic"]
        if topic not in progress[user_key]["courses"][str(course_id)]["topics_covered"]:
            progress[user_key]["courses"][str(course_id)]["topics_covered"].append(topic)

    save_student_progress(progress)
    return progress[user_key]

def get_student_progress(user_email):
    """Get student's progress data"""
    progress = load_student_progress()
    return progress.get(user_email, {
        "courses": {},
        "total_questions_asked": 0,
        "total_chat_sessions": 0,
        "last_activity": None,
        "achievements": []
    })

@app.post("/course/{course_id}/rag/clear")
async def rag_clear_course(course_id: int):
    """Clears the RAG database for a specific course."""
    try:
        collection_name = f"course-{course_id}-rag"
        chroma_client.delete_collection(name=collection_name)
        # Recreate it empty
        chroma_client.get_or_create_collection(name=collection_name)
        return {"status": "cleared"}
    except Exception as e:
        # It might fail if the collection doesn't exist, which is fine.
        logger.warning(f"Could not clear collection for course {course_id}: {e}")
        return {"status": "error", "detail": str(e)}
