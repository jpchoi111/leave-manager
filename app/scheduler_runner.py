import threading
from app import create_app

app = create_app()

# BackgroundScheduler가 실행되는 동안 프로세스 유지
threading.Event().wait()