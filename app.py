import gradio as gr
import requests
import json
import time
import os
import tempfile
from typing import Optional, Dict, Any, List, Tuple
import pandas as pd
from datetime import datetime
import asyncio
from pathlib import Path

# Configuration
API_BASE_URL = "https://llm-expert.onrender.com"
MAX_RETRIES = 3
RETRY_DELAY = 2
REQUEST_TIMEOUT = 30

# Global state management
class AppState:
    def __init__(self):
        self.documents = []
        self.api_health = None
        self.conversation_history = []
        self.processing_docs = set()
    
    def add_message(self, question: str, answer: str):
        self.conversation_history.append({
            "question": question,
            "answer": answer,
            "timestamp": datetime.now().strftime("%H:%M:%S")
        })
    
    def clear_history(self):
        self.conversation_history = []
    
    def add_processing_doc(self, doc_id: str):
        self.processing_docs.add(doc_id)
    
    def remove_processing_doc(self, doc_id: str):
        self.processing_docs.discard(doc_id)

# Initialize global state
app_state = AppState()

# Enhanced API Helper Functions
def make_request_with_retry(method: str, url: str, **kwargs) -> Dict[str, Any]:
    """Make HTTP request with retry logic and better error handling."""
    for attempt in range(MAX_RETRIES):
        try:
            if 'timeout' not in kwargs:
                kwargs['timeout'] = REQUEST_TIMEOUT
            
            response = requests.request(method, url, **kwargs)
            
            # Handle different response status codes
            if response.status_code == 200:
                try:
                    return {"success": True, "data": response.json()}
                except json.JSONDecodeError:
                    return {"success": True, "data": {"message": response.text}}
            elif response.status_code == 422:
                try:
                    error_detail = response.json()
                    return {"success": False, "error": f"Validation Error: {error_detail.get('detail', 'Invalid request format')}", "status_code": 422}
                except json.JSONDecodeError:
                    return {"success": False, "error": "Validation Error: Invalid request format", "status_code": 422}
            elif response.status_code == 404:
                return {"success": False, "error": "Endpoint not found", "status_code": 404}
            elif response.status_code == 500:
                return {"success": False, "error": "Internal server error", "status_code": 500}
            else:
                try:
                    error_data = response.json()
                    error_msg = error_data.get('detail', f'HTTP {response.status_code}')
                except json.JSONDecodeError:
                    error_msg = f"HTTP {response.status_code}: {response.text[:200]}"
                return {"success": False, "error": error_msg, "status_code": response.status_code}
                
        except requests.exceptions.Timeout:
            if attempt < MAX_RETRIES - 1:
                time.sleep(RETRY_DELAY * (attempt + 1))
                continue
            return {"success": False, "error": "Request timeout - API might be slow or unavailable"}
        except requests.exceptions.ConnectionError:
            if attempt < MAX_RETRIES - 1:
                time.sleep(RETRY_DELAY * (attempt + 1))
                continue
            return {"success": False, "error": "Connection error - API is unreachable"}
        except requests.exceptions.RequestException as e:
            return {"success": False, "error": f"Request failed: {str(e)}"}
    
    return {"success": False, "error": "Max retries exceeded"}

def check_api_health() -> Dict[str, Any]:
    """Check if the API is healthy and return detailed status."""
    try:
        result = make_request_with_retry("GET", f"{API_BASE_URL}/healthz")
        if result["success"]:
            return {"status": "healthy", "data": result["data"]}
        else:
            return {"status": "unhealthy", "error": result["error"]}
    except Exception as e:
        return {"status": "unreachable", "error": str(e)}

def validate_file(file_path: str) -> Dict[str, Any]:
    """Validate file before upload."""
    if not file_path or not os.path.exists(file_path):
        return {"valid": False, "error": "File not found"}
    
    file_size = os.path.getsize(file_path)
    max_size = 10 * 1024 * 1024  # 10MB
    
    if file_size > max_size:
        return {"valid": False, "error": f"File too large ({file_size/1024/1024:.1f}MB). Maximum size is 10MB"}
    
    file_ext = Path(file_path).suffix.lower()
    allowed_extensions = {'.pdf', '.txt', '.md', '.docx'}
    
    if file_ext not in allowed_extensions:
        return {"valid": False, "error": f"Unsupported file type: {file_ext}. Allowed: PDF, TXT, MD, DOCX"}
    
    return {"valid": True, "size": file_size, "extension": file_ext}

def upload_document(file_path: str) -> Dict[str, Any]:
    """Upload a document to the API with enhanced error handling."""
    # Validate file first
    validation = validate_file(file_path)
    if not validation["valid"]:
        return {"success": False, "error": validation["error"]}
    
    try:
        filename = os.path.basename(file_path)
        
        # Determine content type based on file extension
        content_type_map = {
            '.pdf': 'application/pdf',
            '.txt': 'text/plain',
            '.md': 'text/markdown',
            '.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
        }
        content_type = content_type_map.get(validation["extension"], 'application/octet-stream')
        
        with open(file_path, 'rb') as f:
            files = {"file": (filename, f, content_type)}
            result = make_request_with_retry("POST", f"{API_BASE_URL}/upload", files=files)
        
        if result["success"]:
            doc_data = result["data"]
            if "id" in doc_data:
                app_state.add_processing_doc(doc_data["id"])
            return result
        else:
            return result
            
    except Exception as e:
        return {"success": False, "error": f"Upload failed: {str(e)}"}

def query_documents(question: str) -> Dict[str, Any]:
    """Query the documents with a question."""
    if not question or not question.strip():
        return {"success": False, "error": "Question cannot be empty"}
    
    try:
        payload = {"question": question.strip()}
        result = make_request_with_retry(
            "POST", 
            f"{API_BASE_URL}/query", 
            json=payload,
            headers={"Content-Type": "application/json"}
        )
        
        return result
        
    except Exception as e:
        return {"success": False, "error": f"Query failed: {str(e)}"}

def get_documents() -> Dict[str, Any]:
    """Get list of uploaded documents with enhanced error handling."""
    try:
        result = make_request_with_retry("GET", f"{API_BASE_URL}/documents")
        return result
    except Exception as e:
        return {"success": False, "error": f"Failed to fetch documents: {str(e)}"}

def check_document_processing_status(doc_id: str) -> Dict[str, Any]:
    """Check if a document is still being processed."""
    try:
        # This assumes the API has a status endpoint - adjust as needed
        result = make_request_with_retry("GET", f"{API_BASE_URL}/documents")
        if result["success"]:
            documents = result["data"].get("documents", [])
            for doc in documents:
                if doc.get("doc_id") == doc_id:
                    return {"success": True, "status": "completed", "doc": doc}
            return {"success": True, "status": "processing"}
        return result
    except Exception as e:
        return {"success": False, "error": str(e)}

# Enhanced Gradio Interface Functions
def handle_file_upload(file_path: str) -> Tuple[str, str]:
    """Handle file upload with improved feedback and validation."""
    if file_path is None:
        return "❌ No file selected", get_document_list()
    
    try:
        # Validate file
        validation = validate_file(file_path)
        if not validation["valid"]:
            return f"❌ {validation['error']}", get_document_list()
        
        # Show file info
        filename = os.path.basename(file_path)
        file_size = validation["size"] / 1024 / 1024  # Convert to MB
        
        upload_status = f"📤 Uploading {filename} ({file_size:.1f}MB)..."
        
        # Upload file
        result = upload_document(file_path)
        
        if result["success"]:
            doc_data = result['data']
            doc_id = doc_data.get('id', 'unknown')[:12]
            status = doc_data.get('status', 'unknown')
            message = doc_data.get('message', 'Upload successful')
            
            # Refresh document list
            docs_response = get_documents()
            if docs_response["success"]:
                app_state.documents = docs_response["data"].get("documents", [])
            
            success_msg = f"""✅ **Upload Successful!**

📁 **File:** {filename}
🆔 **Document ID:** {doc_id}...
⚡ **Status:** {status.title()}
📝 **Message:** {message}

Your document is being processed in the background. You can start asking questions once processing is complete."""
            
            return success_msg, get_document_list()
        else:
            error_msg = f"""❌ **Upload Failed**

📁 **File:** {filename}
🚨 **Error:** {result['error']}

Please try again or check if the file format is supported."""
            return error_msg, get_document_list()
            
    except Exception as e:
        return f"❌ **Unexpected Error:** {str(e)}", get_document_list()

def handle_query(question: str, history: List[Dict]) -> Tuple[List[Dict], str]:
    """Handle user query with improved error handling and context."""
    if not question or not question.strip():
        return history, ""
    
    question = question.strip()
    
    # Check if documents are available
    if not app_state.documents:
        docs_response = get_documents()
        if docs_response["success"]:
            app_state.documents = docs_response["data"].get("documents", [])
    
    if not app_state.documents:
        history.append({"role": "user", "content": question})
        error_msg = """❌ **No Documents Available**

Please upload at least one document before asking questions. 

**Supported formats:** PDF, TXT, MD, DOCX  
**Maximum size:** 10MB per file"""
        history.append({"role": "assistant", "content": error_msg})
        return history, ""
    
    try:
        # Add user message
        history.append({"role": "user", "content": question})
        
        # Show thinking indicator
        thinking_msg = "🤔 Analyzing your question and searching through documents..."
        history.append({"role": "assistant", "content": thinking_msg})
        
        # Query documents
        result = query_documents(question)
        
        # Remove thinking indicator
        history.pop()
        
        if result["success"]:
            answer_data = result["data"]
            
            if isinstance(answer_data, dict) and "answer" in answer_data:
                answer = answer_data["answer"]
            elif isinstance(answer_data, str):
                answer = answer_data
            else:
                answer = str(answer_data)
            
            # Add metadata if available
            formatted_answer = f"""💡 **AI Response:**

{answer}

---
📊 **Query Info:** Searched through {len(app_state.documents)} document(s)  
⏰ **Time:** {datetime.now().strftime('%H:%M:%S')}"""
            
            app_state.add_message(question, answer)
            history.append({"role": "assistant", "content": formatted_answer})
            return history, ""
        else:
            error_msg = f"""❌ **Query Failed**

🚨 **Error:** {result['error']}

**Possible solutions:**
- Check if documents are properly uploaded
- Try rephrasing your question
- Ensure the API service is running"""
            
            history.append({"role": "assistant", "content": error_msg})
            return history, ""
            
    except Exception as e:
        history.append({"role": "assistant", "content": f"❌ **Unexpected Error:** {str(e)}"})
        return history, ""

def get_api_health_status() -> str:
    """Get and format comprehensive API health status."""
    health = check_api_health()
    app_state.api_health = health
    
    if health["status"] == "healthy":
        data = health.get("data", {})
        
        # Extract metrics safely
        doc_count = data.get('indexed_documents', 0)
        chunk_count = data.get('total_chunks_indexed', 0)
        db_size_bytes = data.get('chroma_db_size_bytes', 0)
        db_size_kb = round(db_size_bytes / 1024, 1) if db_size_bytes else 0
        
        return f"""✅ **System Status: ONLINE**

🟢 All services are running smoothly

📊 **System Metrics:**
- 📄 **Indexed Documents:** {doc_count}
- 📚 **Total Chunks:** {chunk_count:,}
- 💾 **Database Size:** {db_size_kb} KB
- ⚡ **Status:** Ready for queries
- 🔄 **Last Check:** {datetime.now().strftime('%H:%M:%S')}

🌐 **API Endpoint:** {API_BASE_URL}"""
    else:
        error_msg = health.get('error', 'Unknown error')
        return f"""❌ **System Status: ERROR**

🔴 Service is currently unavailable

**Error Details:**
{error_msg}

**Troubleshooting:**
- Check your internet connection
- Verify the API endpoint is correct
- Try refreshing the page
- Contact support if the issue persists

🌐 **API Endpoint:** {API_BASE_URL}
🔄 **Last Check:** {datetime.now().strftime('%H:%M:%S')}"""

def get_document_list() -> str:
    """Get formatted document list with enhanced information."""
    docs_response = get_documents()
    if docs_response["success"]:
        documents = docs_response["data"].get("documents", [])
        app_state.documents = documents
        
        if not documents:
            return """📚 **Document Library**

📭 **No documents uploaded yet**

Get started by uploading your first document!

**Supported Formats:**
- 📄 PDF (`.pdf`) - Research papers, reports, books
- 📝 Text (`.txt`) - Plain text documents, notes  
- 📋 Markdown (`.md`) - Documentation, README files
- 📄 Word (`.docx`) - Microsoft Word documents

**Limits:**
- 📏 Maximum file size: 10MB
- 📊 Maximum documents: 20 files"""
        
        doc_list = f"""📚 **Document Library** ({len(documents)} document{'s' if len(documents) != 1 else ''})

"""
        
        # Show recent documents (last 10)
        recent_docs = documents[-10:] if len(documents) > 10 else documents
        
        for i, doc in enumerate(recent_docs, 1):
            filename = doc.get('filename', 'Unknown')
            source_type = doc.get('source_type', 'unknown').upper()
            chunk_count = doc.get('chunk_count', 0)
            doc_id = doc.get('doc_id', 'unknown')[:12]
            
            # Truncate long filenames
            display_name = filename if len(filename) <= 35 else filename[:32] + "..."
            
            doc_list += f"""**{i}.** `{display_name}`
   📁 Type: **{source_type}** | 📊 Chunks: **{chunk_count}** | 🆔 ID: `{doc_id}...`

"""
        
        if len(documents) > 10:
            doc_list += f"\n*Showing 10 most recent of {len(documents)} total documents*"
        
        doc_list += f"""
---
📈 **Total Chunks Indexed:** {sum(doc.get('chunk_count', 0) for doc in documents):,}
🔄 **Last Updated:** {datetime.now().strftime('%H:%M:%S')}"""
        
        return doc_list
    else:
        return f"""❌ **Failed to Load Documents**

**Error:** {docs_response.get('error', 'Unknown error')}

Try clicking "Refresh Documents" or check the system status."""

def handle_sample_question(question: str, history: List[Dict]) -> Tuple[List[Dict], str]:
    """Handle sample question click with the question text in input."""
    return handle_query(question, history)

def clear_chat_history(history: List[Dict]) -> List[Dict]:
    """Clear chat history."""
    app_state.clear_history()
    return []

def refresh_documents() -> str:
    """Refresh document list with loading indicator."""
    return get_document_list()

def refresh_all_status() -> Tuple[str, str]:
    """Refresh both API status and document list."""
    return get_api_health_status(), get_document_list()

# Enhanced CSS with better responsiveness and modern design
custom_css = """
/* Import Google Fonts */
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700&display=swap');

/* Global Styles */
* {
    font-family: 'Inter', -apple-system, BlinkMacSystemFont, sans-serif;
}

/* Main container */
.gradio-container {
    max-width: 1400px !important;
    margin: 0 auto;
    padding: 1rem;
}

/* Header styling */
.header-container {
    background: linear-gradient(135deg, rgba(99, 102, 241, 0.9) 0%, rgba(139, 69, 19, 0.7) 100%);
    padding: 2rem;
    border-radius: 20px;
    margin-bottom: 2rem;
    text-align: center;
    color: white;
    box-shadow: 0 20px 40px rgba(0, 0, 0, 0.1);
}

.header-container h1 {
    font-size: 2.5rem;
    font-weight: 700;
    margin-bottom: 0.5rem;
    text-shadow: 0 2px 4px rgba(0, 0, 0, 0.3);
}

.header-container p {
    font-size: 1.1rem;
    opacity: 0.9;
    margin: 0;
}

/* Status indicators */
.status-healthy {
    background: linear-gradient(145deg, #f0fdf4 0%, #dcfce7 100%);
    border: 1px solid #86efac;
    border-radius: 12px;
    padding: 1.5rem;
    color: #166534;
}

.status-error {
    background: linear-gradient(145deg, #fef2f2 0%, #fee2e2 100%);
    border: 1px solid #fca5a5;
    border-radius: 12px;
    padding: 1.5rem;
    color: #991b1b;
}

/* Chat interface improvements */
.chat-container {
    border-radius: 16px;
    border: 1px solid #e2e8f0;
    background: linear-gradient(145deg, #ffffff 0%, #f8fafc 100%);
    box-shadow: 0 10px 25px rgba(0, 0, 0, 0.08);
}

/* Enhanced file upload */
.file-upload-area {
    background: linear-gradient(145deg, #f0fdf4 0%, #dcfce7 100%);
    border: 2px dashed #22c55e;
    border-radius: 16px;
    padding: 2rem;
    text-align: center;
    transition: all 0.3s ease;
    cursor: pointer;
}

.file-upload-area:hover {
    border-color: #16a34a;
    background: linear-gradient(145deg, #dcfce7 0%, #bbf7d0 100%);
    transform: translateY(-2px);
}

/* Sample question buttons */
.sample-questions {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
    gap: 1rem;
    margin: 1rem 0;
}

.sample-btn {
    background: linear-gradient(135deg, #f1f5f9 0%, #e2e8f0 100%);
    border: 1px solid #cbd5e1;
    border-radius: 12px;
    padding: 1rem 1.5rem;
    cursor: pointer;
    transition: all 0.3s ease;
    text-align: left;
    font-size: 0.95rem;
    color: #334155;
    font-weight: 500;
}

.sample-btn:hover {
    background: linear-gradient(135deg, #e2e8f0 0%, #cbd5e1 100%);
    transform: translateY(-2px);
    box-shadow: 0 8px 16px rgba(0, 0, 0, 0.1);
}

/* Enhanced buttons */
.gradio-button {
    background: linear-gradient(135deg, #6366f1 0%, #8b5cf6 100%) !important;
    border: none !important;
    border-radius: 12px !important;
    font-weight: 600 !important;
    transition: all 0.3s ease !important;
    box-shadow: 0 4px 12px rgba(99, 102, 241, 0.3) !important;
    font-size: 0.95rem !important;
}

.gradio-button:hover {
    transform: translateY(-2px) !important;
    box-shadow: 0 8px 20px rgba(99, 102, 241, 0.4) !important;
}

.gradio-button.secondary {
    background: linear-gradient(135deg, #64748b 0%, #475569 100%) !important;
    box-shadow: 0 4px 12px rgba(100, 116, 139, 0.3) !important;
}

/* Loading states */
.loading {
    opacity: 0.7;
    pointer-events: none;
}

.loading::after {
    content: "";
    position: absolute;
    top: 50%;
    left: 50%;
    width: 20px;
    height: 20px;
    margin: -10px 0 0 -10px;
    border: 2px solid #f3f3f3;
    border-top: 2px solid #3498db;
    border-radius: 50%;
    animation: spin 1s linear infinite;
}

@keyframes spin {
    0% { transform: rotate(0deg); }
    100% { transform: rotate(360deg); }
}

/* Responsive design */
@media (max-width: 768px) {
    .header-container {
        padding: 1.5rem;
    }
    
    .header-container h1 {
        font-size: 2rem;
    }
    
    .sample-questions {
        grid-template-columns: 1fr;
    }
    
    .gradio-container {
        padding: 0.5rem;
    }
}

/* Instructions styling */
.instructions {
    background: linear-gradient(145deg, #fafafa 0%, #f4f4f5 100%);
    border: 1px solid #e4e4e7;
    border-radius: 12px;
    padding: 2rem;
    margin: 1rem 0;
    font-size: 0.95rem;
    line-height: 1.6;
}

.instructions h3 {
    color: #374151;
    margin-bottom: 1rem;
    font-size: 1.2rem;
    font-weight: 600;
}

/* Code blocks */
.instructions code {
    background: #f1f5f9;
    padding: 0.2rem 0.4rem;
    border-radius: 4px;
    font-family: 'Fira Code', monospace;
    font-size: 0.9rem;
}

/* Markdown improvements */
.markdown-content {
    line-height: 1.7;
}

.markdown-content h2 {
    color: #1e293b;
    border-bottom: 2px solid #e2e8f0;
    padding-bottom: 0.5rem;
    margin-bottom: 1rem;
}

.markdown-content h3 {
    color: #334155;
    margin-top: 1.5rem;
    margin-bottom: 0.75rem;
}
"""

# Enhanced sample questions with more variety
SAMPLE_QUESTIONS = [
    "📋 What are the main topics covered in the documents?",
    "📊 Can you provide a comprehensive summary of the key findings?",
    "🎯 What are the most important conclusions or recommendations?",
    "💡 What innovative ideas or insights are presented?",
    "🔬 What research methodology or approach was used?",
    "⚠️ What limitations or challenges are mentioned?",
    "📈 Are there any statistics, data, or quantitative results?",
    "🔍 Can you compare different viewpoints or approaches discussed?"
]

# Create enhanced Gradio interface
def create_interface():
    with gr.Blocks(css=custom_css, title="🔍 RAG Document Assistant", theme=gr.themes.Soft()) as app:
        # Header
        gr.HTML("""
        <div class="header-container">
            <h1>🔍 RAG Document Assistant</h1>
            <p>Transform your documents into intelligent conversations with AI-powered insights and semantic search</p>
        </div>
        """)
        
        with gr.Row():
            # Left Column - Upload and Status
            with gr.Column(scale=1):
                gr.Markdown("## 📤 Upload Documents")
                
                file_input = gr.File(
                    label="Choose your document file",
                    file_types=['.pdf', '.txt', '.md', '.docx'],
                    type="filepath",
                    interactive=True
                )
                
                upload_btn = gr.Button("🚀 Upload & Process Document", variant="primary", size="lg")
                upload_status = gr.Markdown("📁 Select a file to upload (PDF, TXT, MD, DOCX - Max 10MB)")
                
                gr.Markdown("---")
                
                # System Status
                gr.Markdown("## 📊 System Dashboard")
                with gr.Row():
                    status_btn = gr.Button("🔄 Check Status", variant="secondary")
                    refresh_btn = gr.Button("📱 Refresh All", variant="secondary")
                
                api_status = gr.Markdown("Click 'Check Status' to verify system health")
                
                gr.Markdown("---")
                
                # Document Library
                gr.Markdown("## 📚 Document Library")
                doc_refresh_btn = gr.Button("🔄 Refresh Documents", variant="secondary")
                doc_list = gr.Markdown(get_document_list())
                
            # Right Column - Chat Interface
            with gr.Column(scale=2):
                gr.Markdown("## 💬 Intelligent Document Chat")
                
                chatbot = gr.Chatbot(
                    label="AI Document Assistant",
                    height=450,
                    show_label=True,
                    container=True,
                    show_share_button=False,
                    avatar_images=("🙋‍♂️", "🤖"),
                    type="messages",
                    show_copy_button=True
                )
                
                with gr.Row():
                    with gr.Column(scale=4):
                        msg = gr.Textbox(
                            label="Ask a question about your documents",
                            placeholder="🤔 Example: What are the key findings? Can you summarize the main points? What methodology was used?",
                            lines=2,
                            show_label=False,
                            interactive=True
                        )
                    with gr.Column(scale=1, min_width=120):
                        send_btn = gr.Button("🔍 Ask AI", variant="primary", size="lg")
                        clear_btn = gr.Button("🗑️ Clear Chat", variant="secondary")
        
        # Sample Questions Section
        gr.Markdown("## 💡 Sample Questions to Get Started")
        gr.Markdown("*Click any question below to try it with your documents*")
        
        with gr.Row():
            sample_buttons = []
            for i in range(0, len(SAMPLE_QUESTIONS), 4):
                with gr.Column():
                    for j in range(4):
                        if i + j < len(SAMPLE_QUESTIONS):
                            btn = gr.Button(
                                SAMPLE_QUESTIONS[i + j], 
                                variant="secondary",
                                size="sm"
                            )
                            sample_buttons.append(btn)
        
        # Enhanced Instructions
        with gr.Accordion("📖 Complete User Guide & Documentation", open=False):
            gr.Markdown("""
            ## 🚀 Quick Start Guide
            
            ### **Step 1: Upload Your Documents**
            - Click **"Choose your document file"** and select your files
            - Supported formats: **PDF**, **TXT**, **MD**, **DOCX** 
            - Maximum file size: **10MB per file**
            - Click **"Upload & Process"** and wait for confirmation
            - Documents are automatically chunked and indexed using semantic embeddings
            
            ### **Step 2: Ask Intelligent Questions**
            - Type natural language questions in the chat interface
            - Use the sample questions above for inspiration
            - Click **"Ask AI"** or press Enter to submit
            - Get contextual answers powered by Groq LLaMA 3 and Cohere embeddings
            
            ### **Step 3: Explore and Refine**
            - Review conversation history in the chat interface
            - Try different question styles and approaches
            - Use **"Clear Chat"** to start fresh conversations
            - Check system status and document library regularly
            
            ---
            
            ## 🎯 Best Practices for Effective Queries
            
            ### **📝 Question Types That Work Best:**
            - **Summarization:** "Summarize the main findings" or "What are the key points?"
            - **Analysis:** "What patterns emerge from the data?" or "How do these concepts relate?"
            - **Extraction:** "What specific recommendations are made?" or "List the methodology steps"
            - **Comparison:** "Compare different approaches mentioned" or "What are the pros and cons?"
            - **Context:** "What background information is provided?" or "What's the historical context?"
            
            ### **💡 Pro Tips:**
            - Be specific in your questions for more targeted answers
            - Ask follow-up questions to dive deeper into topics
            - Reference specific sections if you know them: "In the methodology section..."
            - Use comparative language: "How does X compare to Y?"
            - Ask for examples: "Can you provide examples of...?"
            
            ---
            
            ## 🔧 Technical Features
            
            ### **🧠 AI Technology Stack:**
            - **Language Model:** Groq LLaMA 3 (70B parameters) for advanced reasoning
            - **Embeddings:** Cohere multilingual embeddings for semantic search
            - **Vector Database:** ChromaDB for efficient similarity search
            - **Text Processing:** Advanced chunking with overlap for context preservation
            - **API Framework:** FastAPI with async processing
            
            ### **📊 Document Processing:**
            - **Smart Chunking:** Documents split into semantic chunks (500-1000 tokens)
            - **Overlap Strategy:** 100-token overlap between chunks for context continuity
            - **Metadata Extraction:** Filename, document type, chunk position tracking
            - **Multi-format Support:** PDF text extraction, Word document parsing, markdown processing
            
            ### **🔍 Search & Retrieval:**
            - **Semantic Search:** Vector similarity using cosine distance
            - **Hybrid Ranking:** Combines semantic similarity with keyword matching
            - **Context Assembly:** Intelligently combines relevant chunks for comprehensive answers
            - **Source Attribution:** Tracks which documents and sections inform each answer
            
            ---
            
            ## ⚙️ System Monitoring
            
            ### **📈 Status Dashboard Features:**
            - **Health Checks:** Real-time API connectivity monitoring
            - **Document Count:** Total indexed documents and chunks
            - **Database Size:** Storage usage and performance metrics
            - **Processing Queue:** Track document processing status
            
            ### **🔄 Refresh Options:**
            - **Check Status:** Verify API health and get system metrics
            - **Refresh Documents:** Update document library display
            - **Refresh All:** Complete system status and document refresh
            
            ---
            
            ## 🛠️ Troubleshooting Guide
            
            ### **📤 Upload Issues:**
            - **File Too Large:** Compress or split files over 10MB
            - **Unsupported Format:** Convert to PDF, TXT, MD, or DOCX
            - **Upload Timeout:** Check internet connection, try smaller files
            - **Processing Stuck:** Wait 2-3 minutes, then refresh documents
            
            ### **💬 Query Problems:**
            - **No Response:** Check if documents are uploaded and processed
            - **Poor Answers:** Try more specific questions or rephrase
            - **API Errors:** Check system status, wait and retry
            - **Timeout Issues:** Break complex questions into smaller parts
            
            ### **🔧 Connection Issues:**
            - **API Unreachable:** Check internet connection and firewall settings
            - **Slow Responses:** API may be under heavy load, please be patient
            - **Error 500:** Server issue, try again in a few minutes
            - **Error 422:** Check question format, avoid special characters
            
            ---
            
            ## 📋 Supported File Formats
            
            | Format | Extension | Best For | Notes |
            |--------|-----------|----------|-------|
            | **PDF** | `.pdf` | Research papers, reports, books | Text extraction, handles most layouts |
            | **Text** | `.txt` | Plain text, notes, transcripts | Fast processing, preserves formatting |
            | **Markdown** | `.md` | Documentation, README files | Maintains structure and headers |
            | **Word** | `.docx` | Microsoft Word documents | Modern Word format only |
            
            ---
            
            ## 🎯 Use Cases & Applications
            
            ### **📚 Academic Research:**
            - Analyze research papers and extract key findings
            - Compare methodologies across multiple studies
            - Summarize literature reviews and meta-analyses
            - Identify research gaps and future directions
            
            ### **💼 Business Intelligence:**
            - Process market research reports and competitive analysis
            - Extract insights from customer feedback and surveys
            - Analyze financial documents and performance reports
            - Summarize meeting notes and strategic documents
            
            ### **📖 Document Analysis:**
            - Legal document review and contract analysis
            - Technical manual consultation and troubleshooting
            - Policy document interpretation and compliance
            - Historical document research and archival work
            
            ### **🎓 Educational Support:**
            - Study guide creation from textbooks and lectures
            - Research paper assistance and citation finding
            - Course material summarization and review
            - Exam preparation and concept clarification
            
            ---
            
            ## 🚀 Advanced Features
            
            ### **🔗 Multi-Document Queries:**
            - Ask questions that span across multiple uploaded documents
            - Compare information from different sources
            - Cross-reference data and findings
            - Build comprehensive understanding from diverse materials
            
            ### **📊 Contextual Understanding:**
            - Maintains conversation context for follow-up questions
            - References previous answers in ongoing discussions
            - Builds upon earlier queries for deeper analysis
            - Provides coherent multi-turn conversations
            
            ### **🎯 Precision Controls:**
            - Asks clarifying questions when queries are ambiguous
            - Provides confidence indicators for uncertain answers
            - Offers alternative interpretations when appropriate
            - Suggests related questions for further exploration
            """)
        
        # Event Handlers
        upload_btn.click(
            fn=handle_file_upload,
            inputs=[file_input],
            outputs=[upload_status, doc_list],
            show_progress=True
        )
        
        send_btn.click(
            fn=handle_query,
            inputs=[msg, chatbot],
            outputs=[chatbot, msg],
            show_progress=True
        ).then(lambda: "", outputs=[msg])
        
        msg.submit(
            fn=handle_query,
            inputs=[msg, chatbot],
            outputs=[chatbot, msg],
            show_progress=True
        ).then(lambda: "", outputs=[msg])
        
        clear_btn.click(
            fn=clear_chat_history,
            inputs=[chatbot],
            outputs=[chatbot]
        )
        
        status_btn.click(
            fn=get_api_health_status,
            outputs=[api_status],
            show_progress=True
        )
        
        doc_refresh_btn.click(
            fn=refresh_documents,
            outputs=[doc_list],
            show_progress=True
        )
        
        refresh_btn.click(
            fn=refresh_all_status,
            outputs=[api_status, doc_list],
            show_progress=True
        )
        
        # Sample question handlers
        for i, btn in enumerate(sample_buttons):
            btn.click(
                fn=lambda q=SAMPLE_QUESTIONS[i]: handle_query(q, []),
                outputs=[chatbot, msg],
                show_progress=True
            )
        
        # Auto-refresh on startup
        app.load(
            fn=refresh_all_status,
            outputs=[api_status, doc_list]
        )
    
    return app

# Application startup
if __name__ == "__main__":
    print("🚀 Starting RAG Document Assistant...")
    print(f"📡 API Endpoint: {API_BASE_URL}")
    print("🔍 Checking API health...")
    
    health = check_api_health()
    if health["status"] == "healthy":
        print("✅ API is healthy and ready!")
    else:
        print(f"⚠️ API Health Check: {health['status']} - {health.get('error', 'Unknown issue')}")
    
    print("🌐 Launching Gradio interface...")
    
    # Create and launch the interface
    app = create_interface()
    
    # Launch with enhanced configuration
    app.launch(
        server_name="0.0.0.0",  # Allow external access
        server_port=7860,       # Default Gradio port
        share=False,            # Set to True for public sharing via gradio.live
        debug=True,             # Enable debug mode for development
        show_error=True,        # Show detailed error messages
        quiet=False,            # Show startup logs
        favicon_path=None,      # Optional: Add custom favicon
        auth=None,              # Optional: Add authentication (username, password)
        max_threads=10,         # Maximum concurrent threads
        prevent_thread_lock=True  # Prevent blocking
    )
