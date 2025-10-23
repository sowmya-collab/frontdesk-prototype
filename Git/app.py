from flask import Flask, render_template_string
from flask import Flask, render_template, redirect, url_for
from flask import Flask, render_template, render_template_string, redirect, url_for
from flask import Flask, render_template, request, jsonify

from flask_sqlalchemy import SQLAlchemy
from datetime import datetime, timedelta
import threading
import uuid
import time

# --------------- Config ---------------
DB_PATH = "sqlite:///helpdesk.db"
# Timeout for pending requests (demo): set to 5 minutes (change for demo to shorter if needed)
PENDING_TIMEOUT_SECONDS = 300  # 300s = 5 minutes (set to 60 for faster demo)
CHECK_INTERVAL_SECONDS = 30

app = Flask(__name__)
app.config['SQLALCHEMY_DATABASE_URI'] = DB_PATH
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

db = SQLAlchemy(app)

# --------------- Models ---------------
class HelpRequest(db.Model):
    __tablename__ = "help_requests"
    id = db.Column(db.String, primary_key=True, default=lambda: str(uuid.uuid4()))
    caller = db.Column(db.String, nullable=False)
    question_text = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    status = db.Column(db.String, default="pending")  # pending / resolved / unresolved
    assigned_to = db.Column(db.String, nullable=True)
    supervisor_response = db.Column(db.Text, nullable=True)
    resolved_at = db.Column(db.DateTime, nullable=True)
    origin_call_id = db.Column(db.String, nullable=True)

class KnowledgeBase(db.Model):
    __tablename__ = "knowledge_base"
    id = db.Column(db.String, primary_key=True, default=lambda: str(uuid.uuid4()))
    question_pattern = db.Column(db.Text, nullable=False)  # naive pattern matching
    answer_text = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    source_request_id = db.Column(db.String, nullable=True)

# --------------- DB init ---------------
with app.app_context():
    db.create_all()

# Seed KB with a sample item
def seed_kb():
    with app.app_context():
        if not KnowledgeBase.query.first():
            kb = KnowledgeBase(
                question_pattern="price of manicure",
                answer_text="Manicure costs ₹500–₹800 depending on add-ons."
            )
            db.session.add(kb)
            db.session.commit()
seed_kb()

# --------------- Utilities ---------------
def find_kb_answer(question_text: str):
    """
    Naive KB lookup: returns first KB entry where pattern occurs as substring (case-insensitive)
    You can replace with vector search / embeddings later.
    """
    q = question_text.lower()
    kbs = KnowledgeBase.query.all()
    for k in kbs:
        if k.question_pattern.lower() in q:
            return k.answer_text
    return None

def simulated_tts_play(caller, text):
    """
    Simulate sending voice/text to the caller. In a real system you'd call LiveKit/TTS.
    Here we log to console and return a payload representing the action.
    """
    ts = datetime.utcnow().isoformat()
    message = f"[TTS -> {caller} at {ts}] {text}"
    print(message)
    return {"caller": caller, "text": text, "timestamp": ts}

def notify_supervisor_simulated(help_request: HelpRequest):
    """
    Simulate texting the supervisor -- in production you'd call webhook or SMS.
    """
    message = f"Supervisor Notification: Need help answering: '{help_request.question_text}' (help_id={help_request.id})"
    print(message)

# --------------- Timeout worker ---------------
def timeout_worker():
    """Marks pending requests older than timeout as 'unresolved'."""
    while True:
        with app.app_context():
            cutoff = datetime.utcnow() - timedelta(seconds=PENDING_TIMEOUT_SECONDS)
            pendings = HelpRequest.query.filter(HelpRequest.status=="pending", HelpRequest.created_at < cutoff).all()
            for p in pendings:
                p.status = "unresolved"
                db.session.add(p)
                # notify caller about delay (simulated)
                simulated_tts_play(p.caller, "We couldn't resolve your question yet. We'll get back to you as soon as possible.")
                print(f"[Timeout] Marked help_request {p.id} as unresolved.")
            if pendings:
                db.session.commit()
        time.sleep(CHECK_INTERVAL_SECONDS)

# Start the worker thread
t = threading.Thread(target=timeout_worker, daemon=True)
t.start()

# --------------- API Endpoints ---------------

@app.route("/api/call", methods=["POST"])
def api_call():
    """
    Simulate receiving a call where ASR has already given us text.
    Body JSON: { "caller": "<phone>", "question_text": "<text>" }
    """
    data = request.get_json()
    if not data or "caller" not in data or "question_text" not in data:
        return jsonify({"error": "caller and question_text required"}), 400

    caller = data["caller"]
    question_text = data["question_text"].strip()

    # 1) Try knowledge base
    kb_answer = find_kb_answer(question_text)
    if kb_answer:
        # Respond directly
        simulated_tts_play(caller, kb_answer)
        return jsonify({"status":"answered_from_kb", "answer":kb_answer}), 200

    # 2) Otherwise create a pending help request and notify supervisor
    hr = HelpRequest(
        caller=caller,
        question_text=question_text,
        origin_call_id=str(uuid.uuid4())
    )
    db.session.add(hr)
    db.session.commit()

    # Inform caller we're escalating
    simulated_tts_play(caller, "Let me check with my supervisor and get back to you.")
    notify_supervisor_simulated(hr)

    return jsonify({"status":"escalated", "help_request_id":hr.id}), 200

@app.route("/api/help_requests", methods=["GET"])
def api_list_help_requests():
    """Return all help requests (for admin UI). Query param ?status=pending/resolved/all"""
    st = request.args.get("status", "all")
    if st == "pending":
        rows = HelpRequest.query.filter_by(status="pending").order_by(HelpRequest.created_at.asc()).all()
    elif st == "resolved":
        rows = HelpRequest.query.filter_by(status="resolved").order_by(HelpRequest.created_at.desc()).all()
    elif st == "unresolved":
        rows = HelpRequest.query.filter_by(status="unresolved").order_by(HelpRequest.created_at.desc()).all()
    else:
        rows = HelpRequest.query.order_by(HelpRequest.created_at.desc()).all()
    def tod(r):
        return {
            "id": r.id,
            "caller": r.caller,
            "question_text": r.question_text,
            "created_at": r.created_at.isoformat(),
            "status": r.status,
            "assigned_to": r.assigned_to,
            "supervisor_response": r.supervisor_response,
            "resolved_at": r.resolved_at.isoformat() if r.resolved_at else None
        }
    return jsonify([tod(r) for r in rows])

@app.route("/api/kb", methods=["GET"])
def api_kb_list():
    kbs = KnowledgeBase.query.order_by(KnowledgeBase.created_at.desc()).all()
    return jsonify([{"id":k.id,"pattern":k.question_pattern,"answer":k.answer_text,"created_at":k.created_at.isoformat()} for k in kbs])

@app.route("/api/supervise/<help_id>", methods=["POST"])
def api_supervise(help_id):
    """
    Supervisor submits an answer for a pending request.
    JSON: { "supervisor": "name", "answer": "text", "add_to_kb": true/false, "kb_pattern": "optional pattern" }
    """
    hr = HelpRequest.query.get(help_id)
    if not hr:
        return jsonify({"error":"help request not found"}), 404
    data = request.get_json() or {}
    supervisor = data.get("supervisor","supervisor")
    answer = data.get("answer","").strip()
    add_to_kb = bool(data.get("add_to_kb", False))
    kb_pattern = data.get("kb_pattern", "").strip()

    if not answer:
        return jsonify({"error":"answer required"}), 400

    # Update help request
    hr.assigned_to = supervisor
    hr.supervisor_response = answer
    hr.status = "resolved"
    hr.resolved_at = datetime.utcnow()
    db.session.add(hr)

    # Add to KB if requested
    if add_to_kb:
        pattern = kb_pattern if kb_pattern else (hr.question_text[:200])
        kb = KnowledgeBase(question_pattern=pattern, answer_text=answer, source_request_id=hr.id)
        db.session.add(kb)

    db.session.commit()

    # Immediately follow up to caller (simulated)
    simulated_tts_play(hr.caller, answer)
    return jsonify({"status":"ok","help_id":hr.id}), 200

# --------------- Admin UI (single simple page) ---------------
ADMIN_TEMPLATE = """
<!doctype html>
<html>
  <head>
    <title>Supervisor UI - Human-in-the-Loop</title>
    <meta charset="utf-8">
    <style>
      body { font-family: Arial, sans-serif; margin: 20px; }
      .container { display:flex; gap:20px; }
      .pane { border:1px solid #ddd; padding:12px; border-radius:6px; width:48%; }
      h2 { margin-top:0 }
      .req { border-bottom:1px solid #eee; padding:8px 0; }
      button { padding:6px 10px; }
      textarea { width:100%; height:80px; }
      input[type="text"] { width:100%; padding:6px; }
    </style>
  </head>
  <body>
    <h1>Supervisor UI (Demo)</h1>
    <p>Pending requests are shown below. Click a request to answer it.</p>

    <div class="container">
      <div class="pane" id="pending-pane">
        <h2>Pending Requests</h2>
        <div id="pending-list">Loading...</div>
      </div>

      <div class="pane">
        <h2>Answer / Resolve</h2>
        <div id="selected">Select a pending request to populate this form.</div>
        <div id="answer-form" style="display:none;">
          <p><strong>Request ID:</strong> <span id="hf-id"></span></p>
          <p><strong>Caller:</strong> <span id="hf-caller"></span></p>
          <p><strong>Question:</strong></p>
          <div id="hf-question" style="background:#f9f9f9;padding:8px;border-radius:4px"></div>
          <p><label>Supervisor name:<br><input id="supervisor-name" type="text" value="Admin"></label></p>
          <p><label>Answer:<br><textarea id="supervisor-answer"></textarea></label></p>
          <p><label><input id="add-to-kb" type="checkbox"> Add answer to KB</label></p>
          <p><label>KB pattern (optional):<br><input id="kb-pattern" type="text" placeholder="short pattern to match future questions"></label></p>
          <p><button id="submit-answer">Submit Answer</button></p>
          <p id="result-msg" style="color:green"></p>
        </div>
      </div>
    </div>

    <hr>
    <h2>Learned Answers (Knowledge Base)</h2>
    <div id="kb-list">Loading...</div>

    <script>
      async function loadPending(){
        const res = await fetch('/api/help_requests?status=pending');
        const items = await res.json();
        const cont = document.getElementById('pending-list');
        if(items.length===0){ cont.innerHTML = '<p>No pending requests.</p>'; return; }
        cont.innerHTML = '';
        items.forEach(it=>{
          const d = document.createElement('div');
          d.className = 'req';
          d.innerHTML = `<strong>${it.caller}</strong> <em>(${new Date(it.created_at).toLocaleString()})</em><div>${it.question_text}</div><div style="margin-top:6px"><button data-id="${it.id}" class="pick">Answer</button></div>`;
          cont.appendChild(d);
        });
        document.querySelectorAll('.pick').forEach(btn=>{
          btn.onclick = ()=>{
            const id = btn.getAttribute('data-id');
            pickRequest(id);
          };
        });
      }
      async function loadKB(){
        const res = await fetch('/api/kb');
        const it = await res.json();
        const el = document.getElementById('kb-list');
        if(it.length===0){ el.innerHTML = '<p>No learned answers yet.</p>'; return; }
        el.innerHTML = '<ul>' + it.map(k=>`<li><strong>${k.pattern}</strong> → ${k.answer} <small>(${new Date(k.created_at).toLocaleString()})</small></li>`).join('') + '</ul>';
      }
      async function pickRequest(id){
        const res = await fetch('/api/help_requests');
        const all = await res.json();
        const hr = all.find(x=>x.id===id);
        if(!hr) return alert('not found');
        document.getElementById('selected').style.display='none';
        document.getElementById('answer-form').style.display='block';
        document.getElementById('hf-id').innerText = hr.id;
        document.getElementById('hf-caller').innerText = hr.caller;
        document.getElementById('hf-question').innerText = hr.question_text;
        document.getElementById('supervisor-answer').value = '';git pull origin main --rebase
        document.getElementById('result-msg').innerText = '';
      }
      document.getElementById('submit-answer').onclick = async ()=>{
        const id = document.getElementById('hf-id').innerText;
        const payload = {
          supervisor: document.getElementById('supervisor-name').value,
          answer: document.getElementById('supervisor-answer').value,
          add_to_kb: document.getElementById('add-to-kb').checked,
          kb_pattern: document.getElementById('kb-pattern').value
        };
        if(!payload.answer) return alert('Please enter an answer.');
        const res = await fetch('/api/supervise/' + id, {
          method: 'POST',
          headers: {'Content-Type':'application/json'},
          body: JSON.stringify(payload)
        });
        const j = await res.json();
        if(res.ok){
          document.getElementById('result-msg').innerText = 'Answer submitted — caller will be notified (simulated).';
          loadPending(); loadKB();
        } else {
          alert('Error: ' + (j.error || 'unknown'));
        }
      };

      // initial load
      loadPending(); loadKB();
      // refresh every 20s
      setInterval(()=>{ loadPending(); loadKB(); }, 20000);
    </script>
  </body>
</html>
"""
@app.route("/admin")
def admin_ui():
    return render_template_string(ADMIN_TEMPLATE)

# --------------- Simple homepage ---------------
@app.route("/")
def home():
    return redirect(url_for('admin_ui'))
@app.route("/caller")
def caller_ui():
    return render_template("caller.html")

# --------------- Run ---------------
if __name__ == "__main__":
    print("Starting app. Supervisor UI: http://127.0.0.1:5000/admin")
    app.run(debug=True)
# Seed KB with a sample item
def seed_kb():
    with app.app_context():
        if not KnowledgeBase.query.first():
            kb1 = KnowledgeBase(
                question_pattern="price of manicure",
                answer_text="Manicure costs ₹500–₹800 depending on add-ons."
            )
            db.session.add(kb1)
            db.session.commit()

# 🌟 Add more known Q&A to the AI
def add_more_kb():
    with app.app_context():
        data = [
            ("haircut price", "Haircut costs ₹300–₹800 depending on hair length."),
            ("facial cost", "Facial services range from ₹700 to ₹1500 based on type."),
            ("spa timings", "Our spa is open from 9 AM to 9 PM every day."),
            ("appointment booking", "You can book appointments by calling +91 9876543210."),
      
            ("hair color price", "Hair coloring starts at ₹1200 for basic tones.")
        ]
        for q, a in data:
            # Avoid duplicates
            exists = KnowledgeBase.query.filter_by(question_pattern=q).first()
            if not exists:
                kb = KnowledgeBase(question_pattern=q, answer_text=a)
                db.session.add(kb)
        db.session.commit()

# Call both functions at startup
seed_kb()
add_more_kb()
