# app/__init__.py
from flask import Flask
from dotenv import load_dotenv
load_dotenv() 
from .config import Config
from .extensions import db, migrate, login_manager, mail
from datetime import timedelta



def create_app():
    app = Flask(__name__)
    app.config.from_object(Config)

    app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(minutes=10)

    # extensions 초기화
    db.init_app(app)
    migrate.init_app(app, db)
    login_manager.init_app(app)
    mail.init_app(app)

    # 로그인 사용자 불러오기 함수 등록
    from .models import User

    @login_manager.user_loader
    def load_user(user_id):
        return User.query.get(int(user_id))

    # 로그인 페이지 지정
    login_manager.login_view = "auth.login"  # auth blueprint 안의 login 함수
    login_manager.login_message = "로그인이 필요합니다."  # 선택사항: 로그인 안내 메시지

    # blueprint import
    from .routes import bp as main_bp 
    from .auth import auth_bp        

    # blueprint 등록
    app.register_blueprint(main_bp)
    app.register_blueprint(auth_bp)  

    # ✅ 스케줄러 시작
    # 스케줄러는 별도 프로세스에서만 실행
    import os

    if os.getenv("RUN_SCHEDULER", "false").lower() == "true":
        from .scheduler import start_scheduler
        start_scheduler(app)

    return app