from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
import pytz

scheduler = BackgroundScheduler(timezone=pytz.timezone("Europe/Berlin"))

def start_scheduler(app):
    from .models import Leave
    from .email import send_email

    @scheduler.scheduled_job(
        CronTrigger(hour=17, minute=43, timezone=pytz.timezone("Europe/Berlin"))
    )
    def send_pending_leaves():
        with app.app_context():
            pending = Leave.query.filter_by(status="Pending").order_by(Leave.start_date).all()

            if not pending:
                return

            lines = []
            for leave in pending:
                lines.append(
                    f"- {leave.user.name} | "
                    f"{leave.start_date} ~ {leave.end_date} | "
                    f"{leave.days}일 | "
                    f"사유: {leave.reason or '-'}"
                )

            body = (
                "오늘 승인 대기 중인 휴가 목록입니다.\n\n"
                + "\n".join(lines)
                + "\n\n"
                + "아래 웹사이트에서 확인 및 승인 부탁드립니다.\n"
                + "http://138.2.156.194/leave-calendar"
            )

            try:
                send_email(
                    to=app.config["PENDING_LEAVE_NOTIFY_EMAIL"],
                    subject=f"[ACI FRA] 휴가 승인 대기 {len(pending)}건",
                    body=body
                )
            except Exception as e:
                print(f"스케줄러 이메일 발송 실패: {e}")

    scheduler.start()
