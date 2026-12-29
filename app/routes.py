# app/routes.py
from flask import Blueprint, render_template, request, redirect, url_for, jsonify, abort, flash, send_file
from datetime import date, datetime, timedelta, time
from .extensions import db
from .models import (
    User,
    Leave,
    LeaveBalance,
    Attendance,
    PublicHoliday,
    CalendarEvent,
    Team,
    EventCategory
)
from flask_login import login_user, logout_user, login_required, current_user
from functools import wraps
from werkzeug.security import check_password_hash
from sqlalchemy.orm import joinedload
from .email import send_email
from docx import Document
from io import BytesIO
import os

auth_bp = Blueprint('auth', __name__, url_prefix='/auth')

@auth_bp.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        email = request.form.get('email')
        password = request.form.get('password')

        user = User.query.filter_by(email=email).first()
        if user and check_password_hash(user.password_hash, password):
            if not user.is_active:
                    flash("비활성화된 계정입니다. 관리자에게 문의하세요.", "danger")
                    return redirect(url_for('auth.login'))
            login_user(user)
            flash("로그인 성공!", "success")
            return redirect(url_for('main.index'))  # 메인 페이지로 이동
        else:
            flash("이메일 또는 비밀번호가 틀렸습니다.", "danger")

    return render_template('login.html')


bp = Blueprint("main", __name__)

def admin_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if current_user.role != "admin":
            abort(403)
        return f(*args, **kwargs)
    return wrapper

@bp.route("/")
@login_required
def index():
    return redirect(url_for("main.calendar"))

# ------------------- 로그 아웃 -------------------
@auth_bp.route('/logout', methods=['POST'])
@login_required
def logout():
    logout_user()
    flash("로그아웃 되었습니다.", "info")
    return redirect(url_for('auth.login'))


# ------------------- 직원 목록 -------------------
@bp.route("/users")
@login_required
def user_list():
    if current_user.role in ("admin", "super_admin"):
        users = (
            User.query
            .filter_by(is_active=True)
            .options(joinedload(User.leave_balances))
            .order_by(User.id)
            .all()
        )
    else:
        users = [current_user]

    return render_template(
        "users.html",
        users=users,
        is_admin=(current_user.role in ("admin", "super_admin"))
    )


# ------------------- 직원 추가 -------------------
@bp.route("/users/add", methods=["GET", "POST"])
@login_required
@admin_required
def add_user():
    teams = Team.query.filter_by(
        is_active=True
    ).order_by(Team.name).all()

    if request.method == "POST":
        email = request.form["email"].strip()

        if User.query.filter_by(email=email).first():
            flash("이미 존재하는 이메일입니다.")
            return redirect(url_for("main.add_user"))

        user = User(
            name=request.form["name"].strip(),
            email=email,
            role=request.form.get("role", "user")
        )

        # 초기 비밀번호
        user.set_password("12345")

        # 선택한 팀 연결
        team_ids = {
            int(value)
            for value in request.form.getlist("team_ids")
            if value.isdigit()
        }

        if team_ids:
            user.teams = Team.query.filter(
                Team.id.in_(team_ids),
                Team.is_active.is_(True)
            ).all()

        db.session.add(user)
        db.session.commit()

        flash(
            f"{user.name} 계정이 생성되었습니다. "
            "초기 비밀번호는 '12345'입니다.",
            "success"
        )

        return redirect(url_for("main.user_list"))

    return render_template("add_user.html", teams=teams)

# ------------------- 직원 수정 -------------------
@bp.route("/users/edit/<int:user_id>", methods=["GET", "POST"])
@login_required
@admin_required
def edit_user(user_id):
    user = User.query.get_or_404(user_id)

    if request.method == "POST":
        name = request.form["name"].strip()
        email = request.form["email"].strip()

        # 다른 직원이 동일한 이메일을 사용하는지 확인
        existing_user = User.query.filter(
            User.email == email,
            User.id != user.id
        ).first()

        if existing_user:
            flash("이미 사용 중인 이메일입니다.", "danger")
            return redirect(url_for("main.edit_user", user_id=user.id))

        user.name = name
        user.email = email

        role = request.form.get("role", "user")
        if role in ("user", "admin"):
            user.role = role

        # 현재 비활성화된 팀 소속은 기존 사용자에게만 유지 가능
        current_inactive_ids = {
            team.id for team in user.teams
            if not team.is_active
        }

        active_teams = Team.query.filter_by(is_active=True).all()
        allowed_team_ids = {
            team.id for team in active_teams
        } | current_inactive_ids

        selected_team_ids = {
            int(value)
            for value in request.form.getlist("team_ids")
            if value.isdigit()
        }

        selected_team_ids &= allowed_team_ids

        user.teams = (
            Team.query.filter(
                Team.id.in_(selected_team_ids)
            ).all()
            if selected_team_ids else []
        )

        db.session.commit()

        flash(f"{user.name} 계정 정보가 수정되었습니다.", "success")
        return redirect(url_for("main.user_list"))

    # 활성 팀 + 현재 소속된 비활성 팀
    teams = Team.query.filter_by(is_active=True).order_by(Team.name).all()

    inactive_current_teams = [
        team for team in user.teams
        if not team.is_active
    ]

    teams.extend(inactive_current_teams)

    return render_template(
        "edit_user.html",
        user=user,
        teams=teams
    )

# ------------------- 직원 삭제 -------------------
@bp.route("/users/delete/<int:user_id>", methods=["POST"])
@login_required
@admin_required
def delete_user(user_id):
    user = User.query.get_or_404(user_id)

    user.original_email = user.email
    user.email = f"deleted_{user.id}_{user.email}"
    user.is_active = False
    user.deleted_at = datetime.utcnow()

    db.session.commit()

    flash(f"{user.name} 계정이 비활성화되었습니다. 기록은 유지됩니다.", "success")
    return redirect(url_for("main.user_list"))


# ------------------- 비밀번호 변경 -------------------
@bp.route("/auth/change-password", methods=["GET", "POST"])
@login_required
def change_password():
    if request.method == "POST":
        current_password = request.form["current_password"]
        new_password = request.form["new_password"]
        new_password_confirm = request.form["new_password_confirm"]

        if not check_password_hash(current_user.password_hash, current_password):
            flash("현재 비밀번호가 올바르지 않습니다.", "danger")
            return redirect(url_for("main.change_password"))

        if new_password != new_password_confirm:
            flash("새 비밀번호가 일치하지 않습니다.", "danger")
            return redirect(url_for("main.change_password"))

        current_user.set_password(new_password)
        db.session.commit()

        flash("비밀번호가 변경되었습니다.", "success")
        return redirect(url_for("main.index"))

    return render_template("change_password.html")


# ------------------- 휴가 목록 -------------------
@bp.route("/leaves")
@login_required
def leave_list():
    if current_user.role == "admin":
        leaves = Leave.query
    else:
        leaves = Leave.query.filter_by(user_id=current_user.id)

    today = date.today()
    view = request.args.get("view", "pending")
    offset = request.args.get("offset", 0, type=int)
    label = ""

    if view == "pending":
        leaves = leaves.filter(Leave.status == "Pending")

    elif view == "week":
        start_of_week = today - timedelta(days=today.weekday()) + timedelta(weeks=offset)
        end_of_week = start_of_week + timedelta(days=6)
        leaves = leaves.filter(Leave.start_date <= end_of_week, Leave.end_date >= start_of_week)
        label = f"{start_of_week.strftime('%Y.%m.%d')} ~ {end_of_week.strftime('%Y.%m.%d')}"

    elif view == "month":
        month = ((today.month - 1 + offset) % 12) + 1
        year = today.year + ((today.month - 1 + offset) // 12)
        start_of_month = date(year, month, 1)
        if month == 12:
            end_of_month = date(year + 1, 1, 1) - timedelta(days=1)
        else:
            end_of_month = date(year, month + 1, 1) - timedelta(days=1)
        leaves = leaves.filter(Leave.start_date <= end_of_month, Leave.end_date >= start_of_month)
        label = f"{year}년 {month}월"

    elif view == "year":
        year = today.year + offset
        start_of_year = date(year, 1, 1)
        end_of_year = date(year, 12, 31)
        leaves = leaves.filter(Leave.start_date <= end_of_year, Leave.end_date >= start_of_year)
        label = f"{year}년"

    leaves = leaves.order_by(Leave.start_date).all()
    return render_template("leave_list.html", leaves=leaves, view=view, offset=offset, today=today, label=label)

# ------------------- 휴가 및 외출 통합 목록 -------------------

@bp.route("/leave-outing-list")
@login_required
def leave_outing_list():
    tab = request.args.get("tab", "leave")
    status = request.args.get("status", "Pending")

    if tab not in ("leave", "outing"):
        tab = "leave"

    if status not in ("all", "Pending", "Approved", "Rejected"):
        status = "all"

    is_admin = current_user.role in ("admin", "super_admin")

    # 휴가 조회
    leave_query = Leave.query

    if not is_admin:
        leave_query = leave_query.filter_by(user_id=current_user.id)

    if status != "all":
        leave_query = leave_query.filter_by(status=status)

    leave_records = leave_query.order_by(
        Leave.start_date.desc()
    ).all()

    # 외출 조회
    outing_query = Attendance.query.filter_by(type="outing")

    if not is_admin:
        outing_query = outing_query.filter_by(user_id=current_user.id)

    if status != "all":
        outing_query = outing_query.filter_by(status=status)

    outing_records = outing_query.order_by(
        Attendance.date.desc()
    ).all()

    records = leave_records if tab == "leave" else outing_records

    return render_template(
        "leave_outing_list.html",
        records=records,
        tab=tab,
        status=status,
        is_admin=is_admin
    )

# ------------------- 연차 추가 -------------------
@bp.route("/leave-balance/add", methods=["GET", "POST"])
def add_leave_balance():
    user_id = request.args.get("user_id", type=int)
    if request.method == "POST":
        user_id = int(request.form["user_id"])
        year = int(request.form["year"])
        total_days = float(request.form["total_days"])
        balance = LeaveBalance.query.filter_by(user_id=user_id, year=year).first()
        if balance:
            balance.total_days = total_days
        else:
            balance = LeaveBalance(user_id=user_id, year=year, total_days=total_days)
            db.session.add(balance)
        db.session.commit()
        return redirect(url_for("main.user_list"))

    if user_id:
        users = User.query.filter_by(id=user_id).all()
    else:
        users = User.query.all()
    return render_template("leave_balance_form.html", users=users)


# ------------------- 남은 연차 수정 -------------------
@bp.route("/leave-balance/edit/<int:user_id>", methods=["GET", "POST"])
@login_required
@admin_required
def edit_leave_balance(user_id):
    user = User.query.get_or_404(user_id)

    # 연도 목록 (연차가 있는 연도 기준)
    years = sorted({b.year for b in user.leave_balances})
    if not years:
        flash("연차 데이터가 없습니다.", "warning")
        return redirect(url_for("main.user_list"))

    # 선택 연도 (GET: 첫 번째 연도, POST: 폼에서 선택)
    year = request.form.get("year", type=int) or years[0]

    # 해당 연도 연차 가져오기, 없으면 새로 생성
    balance = LeaveBalance.query.filter_by(user_id=user.id, year=year).first()
    if not balance:
        balance = LeaveBalance(user_id=user.id, year=year, total_days=15.0, used_days=0.0)
        db.session.add(balance)
        db.session.commit()
        db.session.refresh(user)

    if request.method == "POST":

        if request.form.get("action") != "save":
            return render_template(
                "leave_balance_edit.html",
                user=user,
                balance=balance,
                years=years
            )

        # 총 연차, 사용 연차 입력
        total_days = float(request.form.get("total_days", balance.total_days))
        used_days = float(request.form.get("used_days", balance.used_days))

        # 🔐 안전 체크
        if used_days > total_days:
            flash("사용 연차는 총 연차를 초과할 수 없습니다.", "danger")
            return redirect(request.url)

        balance.total_days = total_days
        balance.used_days = used_days

        # 남은 연차 계산
        remaining = total_days - used_days

        # Pending 휴가 차감
        pending_days = sum(
            l.days for l in Leave.query.filter(
                Leave.user_id == user.id,
                Leave.status == "Pending",
                db.extract("year", Leave.start_date) == year
            )
        )

        balance.available_days = max(remaining - pending_days, 0)

        db.session.commit()
        db.session.refresh(user)

        flash("연차 정보가 수정되었습니다.", "success")
        return redirect(url_for("main.user_list"))

    return render_template(
        "leave_balance_edit.html",
        user=user,
        balance=balance,
        years=years
    )

# ------------------- 휴가 캘린더 -------------------
@bp.route("/leave-calendar")
@login_required
def leave_calendar():
    pending_leaves = []

    if current_user.role in ("admin", "super_admin"):
        pending_leaves = (
            Leave.query
            .filter_by(status="Pending")
            .order_by(Leave.start_date)
            .all()
        )
    else:
        pending_leaves = (
            Leave.query
            .filter_by(
                user_id=current_user.id,
                status="Pending"
            )
            .order_by(Leave.start_date)
            .all()
        )

    # 직원 선택 목록은 name 기준으로 별도 관리
    if current_user.name == "admin":
        users = User.query.filter_by(is_active=True).all()
    else:
        users = []

    return render_template(
        "index.html",
        users=users,
        pending_leaves=pending_leaves
    )



# ------------------- 휴가 신청 -------------------
@bp.route("/leaves/add", methods=["GET", "POST"])
@login_required
def add_leave():
    users = User.query.all() if current_user.name == "admin" else [current_user]

    if request.method == "POST":
        user = User.query.get_or_404(int(request.form["user_id"]))

        if current_user.name != "admin" and user.id != current_user.id:
            abort(403)

        leave = Leave(
            user_id=user.id,
            start_date=datetime.strptime(
                request.form["start_date"], "%Y-%m-%d"
            ),
            end_date=datetime.strptime(
                request.form["end_date"], "%Y-%m-%d"
            ),
            half_day="half_day" in request.form,
            reason=request.form["reason"],
            status="Pending"
        )

        # 날짜 역전 방지
        if leave.end_date < leave.start_date:
            flash("종료일은 시작일보다 빠를 수 없습니다.", "danger")
            return redirect(url_for("main.add_leave"))

        # 날짜 중복 체크
        overlapping_leave = Leave.query.filter(
            Leave.user_id == user.id,
            Leave.status != "Rejected",
            Leave.start_date <= leave.end_date,
            Leave.end_date >= leave.start_date
        ).first()

        if overlapping_leave:
            flash("이미 해당 기간에 신청된 휴가가 있습니다.", "danger")
            return redirect(url_for("main.add_leave"))

        # 사용 일수 확인
        used_days = leave.days

        if used_days <= 0:
            flash("선택한 기간에 사용 가능한 평일이 없습니다.", "danger")
            return redirect(url_for("main.add_leave"))

        # 연차 잔여 일수를 연도별로 준비
        balances = (
            LeaveBalance.query
            .filter_by(user_id=user.id)
            .order_by(LeaveBalance.year.asc())
            .all()
        )

        available_by_year = {
            balance.year: round(
                (balance.total_days or 0.0) -
                (balance.used_days or 0.0),
                1
            )
            for balance in balances
        }

        # 기존 Pending 신청을 신청 순서대로 재배정
        pending_leaves = (
            Leave.query
            .filter_by(
                user_id=user.id,
                status="Pending"
            )
            .order_by(Leave.id.asc())
            .all()
        )

        # 새 신청도 마지막 순서에 추가
        pending_leaves.append(leave)

        for pending_leave in pending_leaves:
            remaining = pending_leave.days
            deduction_details = []

            # 오래된 연도부터 차감 예정 일수 계산
            for year in sorted(available_by_year.keys()):

                if year > pending_leave.start_date.year:
                    continue

                available = available_by_year[year]

                if available <= 0:
                    continue

                deduct = min(available, remaining)

                deduction_details.append({
                    "year": year,
                    "days": round(deduct, 1)
                })

                available_by_year[year] = round(
                    available - deduct, 1
                )

                remaining = round(remaining - deduct, 1)

                if remaining <= 0:
                    break

            # 기존 Pending 신청부터 연차가 부족한 경우
            if remaining > 0:
                db.session.rollback()
                flash(
                    "기존 대기 중인 휴가 또는 신규 신청에 필요한 "
                    "연차가 부족합니다. 연차 정보를 확인해주세요.",
                    "danger"
                )
                return redirect(url_for("main.add_leave"))

            # 연도별 차감 예정 내역 저장
            pending_leave.deduction_details = deduction_details

        db.session.add(leave)
        db.session.commit()

        # 신청자에게 이메일 발송
        try:
            send_email(
                to=user.email,
                subject="휴가 신청 완료",
                body=f"""{user.name}님, 휴가 신청이 접수되었습니다.

- 기간: {leave.start_date} ~ {leave.end_date}
- 일수: {leave.days}일
- 사유: {leave.reason or '-'}

승인 후 별도 안내 드립니다."""
            )
        except Exception as e:
            print(f"이메일 발송 실패: {e}")

        return redirect(request.referrer or url_for("main.leave_list"))

    return render_template("add_leave.html", users=users)

# ------------------- 휴가 승인 -------------------
@bp.route("/leaves/<int:leave_id>/approve", methods=["POST"])
@login_required
@admin_required
def approve_leave(leave_id):
    leave = Leave.query.get_or_404(leave_id)

    if leave.status != "Pending":
        return "이미 처리된 휴가입니다.", 400

    user = leave.user
    days_to_use = leave.days

    # 사용 가능한 연차를 오래된 연도부터 조회
    balances = (
        LeaveBalance.query
        .filter(
            LeaveBalance.user_id == user.id,
            LeaveBalance.year <= leave.start_date.year
        )
        .order_by(LeaveBalance.year.asc())
        .all()
    )

    remaining = days_to_use
    deduction_details = []

    for balance in balances:
        balance.used_days = balance.used_days or 0.0

        total_days = balance.total_days or 0.0
        available = total_days - balance.used_days

        if available <= 0:
            continue

        deduct = min(available, remaining)

        balance.used_days += deduct
        remaining -= deduct

        # 실제 차감한 연도와 일수 기록
        deduction_details.append({
            "year": balance.year,
            "days": round(deduct, 1)
        })

        if remaining <= 0:
            break

    # 연차 부족 시 모든 변경 취소
    if remaining > 0:
        db.session.rollback()
        return "연차가 부족하여 승인할 수 없습니다.", 400

    # 실제 차감 내역 저장
    leave.deduction_details = deduction_details
    leave.status = "Approved"

    db.session.commit()

    return redirect(request.referrer or url_for("main.leave_list"))


# ------------------- 휴가 신청서 다운로드 -------------------
@bp.route("/leaves/<int:leave_id>/form", methods=["GET"])
@login_required
def download_leave_form(leave_id):
    from docx import Document
    from io import BytesIO
    from flask import send_file, current_app
    import os

    leave = Leave.query.get_or_404(leave_id)

    # 권한 체크
    if current_user.role not in ("admin", "super_admin") and leave.user_id != current_user.id:
        abort(403)

    user = leave.user
    year = leave.start_date.year

    # 잔여 연차 계산

    # 신청 가능 연도별 잔여 일수 합산
    requestable = user.requestable_leave_by_year

    remaining = round(
        sum(float(days) for days in requestable.values()),
        1
    )

    # 승인자
    approver = current_user

    # 템플릿 열기
    template_path = os.path.join(current_app.root_path, "static", "Leave_form.docx")
    doc = Document(template_path)

    paras = doc.paragraphs

    # [5] Name:
    paras[5].runs[0].text = f"Name: {user.name}"
    paras[5].runs[1].text = ""

    # [7] Abteilung: 공백 유지
    # paras[7] 그대로

    # [9] Antragsdatum: 신청일 = 오늘
    paras[9].runs[0].text = f"Antragsdatum: {date.today().strftime('%d.%m.%Y')}"

    # [11] E-Mail:
    paras[11].runs[0].text = f"E-Mail: {user.email}"
    paras[11].runs[1].text = ""

    # [15] Urlaubsbeginn:
    paras[15].runs[0].text = f"Urlaubsbeginn: {leave.start_date.strftime('%d.%m.%Y')}"

    # [17] Urlaubsende:
    paras[17].runs[0].text = f"Urlaubsende: {leave.end_date.strftime('%d.%m.%Y')}"
    paras[17].runs[1].text = ""

    # [19] Anzahl der Urlaubstage:
    paras[19].runs[0].text = f"Anzahl der Urlaubstage: {leave.days}"
    paras[19].runs[1].text = ""
    paras[19].runs[2].text = ""
    paras[19].runs[3].text = ""
    paras[19].runs[4].text = "Tage"

    # [21] Resturlaubstage:
    paras[21].runs[0].text = f"Resturlaubstage: {remaining}"
    paras[21].runs[1].text = ""
    paras[21].runs[2].text = ""
    paras[21].runs[3].text = " Tage"

    # [23] Grund: 사유는 다음 단락에 삽입 (빈 단락 25)
    # 사유가 있으면 다음 단락에 추가
    if leave.reason:
        paras[25].text = leave.reason

    # 메모리에 저장 후 전송
    buffer = BytesIO()
    doc.save(buffer)
    buffer.seek(0)

    filename = f"Urlaubsantrag_{user.name}_{leave.start_date.strftime('%Y%m%d')}.docx"
    return send_file(
        buffer,
        as_attachment=True,
        download_name=filename,
        mimetype="application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )

# ------------------- 휴가 반려 -------------------
@bp.route("/leaves/<int:leave_id>/reject", methods=["POST"])
@login_required
@admin_required
def reject_leave(leave_id):
    leave = Leave.query.get_or_404(leave_id)
    if leave.status != "Pending":
        return "이미 처리된 휴가입니다.", 400
    leave.status = "Rejected"
    db.session.commit()
    return redirect(request.referrer or url_for("main.leave_list"))


# ------------------- 휴가 삭제 -------------------
@bp.route("/leaves/<int:leave_id>/delete", methods=["POST"])
@login_required
def delete_leave(leave_id):
    leave = Leave.query.get_or_404(leave_id)

    # 본인 휴가가 아니고 admin도 아니면 차단
    if current_user.role != "admin" and leave.user_id != current_user.id:
        abort(403)

    # 일반 유저는 승인된 휴가 삭제 불가
    if current_user.role != "admin" and leave.status == "Approved":
        flash("승인된 휴가는 삭제할 수 없습니다.", "danger")
        return redirect(url_for("main.leave_list"))

    # 승인된 휴가라면 실제 차감 내역을 기준으로 복구
    if leave.status == "Approved":

        # 과거 승인 건처럼 차감 내역이 없는 경우 임의 복구 금지
        if not leave.deduction_details:
            flash(
                "이 휴가는 연도별 차감 기록이 없어 자동 복구할 수 없습니다. "
                "관리자가 연차 내역을 확인해야 합니다.",
                "danger"
            )
            return redirect(request.referrer or url_for("main.leave_list"))

        for detail in leave.deduction_details:
            balance = LeaveBalance.query.filter_by(
                user_id=leave.user_id,
                year=detail["year"]
            ).first()

            if not balance:
                db.session.rollback()
                flash(
                    f"{detail['year']}년 연차 정보가 없어 삭제할 수 없습니다.",
                    "danger"
                )
                return redirect(request.referrer or url_for("main.leave_list"))

            balance.used_days = max(
                (balance.used_days or 0.0) - float(detail["days"]),
                0.0
            )

    db.session.delete(leave)
    db.session.commit()

    flash("휴가가 삭제되었습니다.", "success")

    view_unit = request.form.get("view_unit", "month")
    return redirect(
        request.referrer or
        url_for("main.leave_list", view_unit=view_unit)
    )


# ------------------- 휴가 수정 -------------------
@bp.route("/leaves/<int:leave_id>/edit", methods=["GET", "POST"])
@login_required
def edit_leave(leave_id):
    leave = Leave.query.get_or_404(leave_id)

    if current_user.name != "admin" and leave.user_id != current_user.id:
        abort(403)

    users = User.query.all() if current_user.name == "admin" else None

    if request.method == "POST":
        view_unit = request.form.get("view_unit", "week")

        # 기존 정보 백업
        old_user_id = leave.user_id
        old_status = leave.status

        # 새 정보 입력
        try:
            new_user_id = (
                int(request.form["user_id"])
                if current_user.name == "admin"
                else old_user_id
            )

            new_start_date = datetime.strptime(
                request.form["start_date"], "%Y-%m-%d"
            )
            new_end_date = datetime.strptime(
                request.form["end_date"], "%Y-%m-%d"
            )

        except (ValueError, KeyError):
            flash("입력 정보가 올바르지 않습니다.", "danger")
            return redirect(request.url)

        if new_end_date < new_start_date:
            flash("종료일은 시작일보다 빠를 수 없습니다.", "danger")
            return redirect(request.url)

        new_user = User.query.get_or_404(new_user_id)

        # 날짜 중복 체크
        overlapping_leave = Leave.query.filter(
            Leave.user_id == new_user_id,
            Leave.id != leave.id,
            Leave.status != "Rejected",
            Leave.start_date <= new_end_date,
            Leave.end_date >= new_start_date
        ).first()

        if overlapping_leave:
            flash("이미 해당 기간에 신청된 휴가가 있습니다.", "danger")
            return redirect(request.url)

        # 기존 Approved 휴가의 실제 차감 내역 확인
        if old_status == "Approved":
            if not leave.deduction_details:
                flash(
                    "기존 연차 차감 기록이 없어 수정할 수 없습니다. "
                    "관리자가 연차 내역을 확인해야 합니다.",
                    "danger"
                )
                return redirect(request.url)

            # 복구 대상 연차가 모두 존재하는지 먼저 확인
            for detail in leave.deduction_details:
                balance = LeaveBalance.query.filter_by(
                    user_id=old_user_id,
                    year=detail["year"]
                ).first()

                if not balance:
                    flash(
                        f"{detail['year']}년 연차 정보가 없어 수정할 수 없습니다.",
                        "danger"
                    )
                    return redirect(request.url)

            # 기존 승인 휴가의 실제 사용 연차 복구
            for detail in leave.deduction_details:
                balance = LeaveBalance.query.filter_by(
                    user_id=old_user_id,
                    year=detail["year"]
                ).first()

                balance.used_days = max(
                    (balance.used_days or 0.0) - float(detail["days"]),
                    0.0
                )

        # 휴가 정보 변경
        leave.user_id = new_user_id
        leave.start_date = new_start_date
        leave.end_date = new_end_date
        leave.half_day = "half_day" in request.form
        leave.reason = request.form["reason"]

        new_days = leave.days

        if new_days <= 0:
            db.session.rollback()
            flash("선택한 기간에 사용 가능한 평일이 없습니다.", "danger")
            return redirect(request.url)

        # --------------------------------------------------
        # Pending: 실제 사용 연차는 변경하지 않고 예약 내역만 재계산
        # --------------------------------------------------
        def recalculate_pending(user_id):
            balances = (
                LeaveBalance.query
                .filter_by(user_id=user_id)
                .order_by(LeaveBalance.year.asc())
                .all()
            )

            available_by_year = {
                balance.year: round(
                    (balance.total_days or 0.0) -
                    (balance.used_days or 0.0),
                    1
                )
                for balance in balances
            }

            pending_leaves = (
                Leave.query
                .filter_by(
                    user_id=user_id,
                    status="Pending"
                )
                .order_by(Leave.id.asc())
                .all()
            )

            for pending_leave in pending_leaves:
                remaining = pending_leave.days
                details = []

                for year in sorted(available_by_year.keys()):
                    if year > pending_leave.start_date.year:
                        continue

                    available = available_by_year[year]

                    if available <= 0:
                        continue

                    deduct = min(available, remaining)

                    details.append({
                        "year": year,
                        "days": round(deduct, 1)
                    })

                    available_by_year[year] = round(
                        available - deduct, 1
                    )

                    remaining = round(remaining - deduct, 1)

                    if remaining <= 0:
                        break

                if remaining > 0:
                    return False

                pending_leave.deduction_details = details

            return True

        if old_status == "Pending":

            # 신청자가 변경되었다면 기존 신청자의 예약부터 재계산
            if old_user_id != new_user_id:
                if not recalculate_pending(old_user_id):
                    db.session.rollback()
                    flash(
                        "기존 신청자의 대기 중인 연차를 재배정할 수 없습니다.",
                        "danger"
                    )
                    return redirect(request.url)

            # 변경된 신청자의 Pending 예약 재계산
            if not recalculate_pending(new_user_id):
                db.session.rollback()
                flash(
                    "수정된 휴가를 포함하여 신청 가능한 연차가 부족합니다.",
                    "danger"
                )
                return redirect(request.url)

        # --------------------------------------------------
        # Approved: 수정된 휴가를 실제 연차에서 다시 차감
        # --------------------------------------------------
        elif old_status == "Approved":

            balances = (
                LeaveBalance.query
                .filter(
                    LeaveBalance.user_id == new_user_id,
                    LeaveBalance.year <= new_start_date.year
                )
                .order_by(LeaveBalance.year.asc())
                .all()
            )

            remaining = new_days
            new_details = []

            for balance in balances:
                available = (
                    (balance.total_days or 0.0) -
                    (balance.used_days or 0.0)
                )

                if available <= 0:
                    continue

                deduct = min(available, remaining)

                balance.used_days = round(
                    (balance.used_days or 0.0) + deduct,
                    1
                )

                new_details.append({
                    "year": balance.year,
                    "days": round(deduct, 1)
                })

                remaining = round(remaining - deduct, 1)

                if remaining <= 0:
                    break

            if remaining > 0:
                db.session.rollback()
                flash(
                    "수정된 휴가에 필요한 연차가 부족합니다.",
                    "danger"
                )
                return redirect(request.url)

            leave.deduction_details = new_details


        db.session.commit()

        flash("휴가 정보가 수정되었습니다.", "success")

        return_to = request.form.get("return_to", "leave_list")

        if return_to == "leave_outing_list":
            tab = request.form.get("return_tab", "leave")
            status = request.form.get("return_status", "all")

            if tab not in ("leave", "outing"):
                tab = "leave"

            if status not in ("all", "Pending", "Approved", "Rejected"):
                status = "all"

            return redirect(url_for(
                "main.leave_outing_list",
                tab=tab,
                status=status
            ))

        elif return_to == "leave_calendar":
            return redirect(url_for("main.leave_calendar"))

        else:
            view = request.form.get("return_view", "month")
            offset = request.form.get("return_offset", 0, type=int)

            return redirect(url_for(
                "main.leave_list",
                view=view,
                offset=offset
            ))

    # GET 요청 처리
    view_unit = request.args.get("view_unit", "month")

    return_to = request.args.get("return_to", "leave_list")
    return_tab = request.args.get("return_tab", "leave")
    return_status = request.args.get("return_status", "all")
    return_view = request.args.get("view", "month")
    return_offset = request.args.get("offset", 0, type=int)

    return render_template(
        "edit_leave.html",
        leave=leave,
        users=users,
        view_unit=view_unit,
        return_to=return_to,
        return_tab=return_tab,
        return_status=return_status,
        return_view=return_view,
        return_offset=return_offset
    )



@bp.route("/attendance")
@login_required
def attendance_list():

    if current_user.role == "admin":
        attendances = Attendance.query.order_by(Attendance.date.desc()).all()
    else:
        attendances = Attendance.query.filter_by(
            user_id=current_user.id
        ).order_by(Attendance.date.desc()).all()

    return render_template(
        "attendance_list.html",
        attendances=attendances,
        is_admin=(current_user.role == "admin")
    )

# ------------------- 지각 등록 -------------------
@bp.route("/attendance/late/add", methods=["GET", "POST"])
@login_required
@admin_required
def add_late():
    users = User.query.all()
    current_date = date.today().isoformat() 

    if request.method == "POST":
        user_id = int(request.form["user_id"])
        date_value = datetime.strptime(request.form["date"], "%Y-%m-%d").date()
        start_time = datetime.strptime(request.form["start_time"], "%H:%M").time()
        end_time = datetime.strptime(request.form["end_time"], "%H:%M").time()

        duration = int(
            (datetime.combine(date_value, end_time) -
             datetime.combine(date_value, start_time)
            ).total_seconds() // 60
        )

        attendance = Attendance(
            user_id=user_id,
            date=date_value,
            type="late",
            start_time=start_time,
            end_time=end_time,
            duration_minutes=duration,
            status="Approved"  # 바로 확정
        )

        db.session.add(attendance)
        db.session.commit()

        return redirect(url_for("main.user_list"))

    return render_template("add_late.html", users=users)

# ------------------- 외출 신청 -------------------
@bp.route("/attendance/outing/add", methods=["GET", "POST"])
@login_required
def add_outing():
    if request.method == "POST":
        date_value = datetime.strptime(request.form["date"], "%Y-%m-%d").date()
        start_time = datetime.strptime(request.form["start_time"], "%H:%M").time()
        end_time = datetime.strptime(request.form["end_time"], "%H:%M").time()

        if start_time.minute % 15 != 0 or end_time.minute % 15 != 0:
            flash("시간은 15분 단위로 입력해주세요 (00, 15, 30, 45).")
            return redirect(request.url)

        duration = int(
            (datetime.combine(date_value, end_time) -
             datetime.combine(date_value, start_time)
            ).total_seconds() // 60
        )

        attendance = Attendance(
            user_id=current_user.id,
            date=date_value,
            type="outing",
            start_time=start_time,
            end_time=end_time,
            duration_minutes=duration,
            reason=request.form.get("reason"),
            status="Pending"
        )

        db.session.add(attendance)
        db.session.commit()

        return redirect(url_for("main.index"))

    return render_template("add_outing.html")

# ------------------- 외출 승인 -------------------
@bp.route("/attendance/<int:att_id>/approve", methods=["POST"])
@login_required
@admin_required
def approve_attendance(att_id):
    att = Attendance.query.get_or_404(att_id)

    if att.status != "Pending":
        return "이미 처리되었습니다.", 400

    att.status = "Approved"
    db.session.commit()

    return redirect(url_for("main.index"))


# ------------------- 외출 반려 -------------------
@bp.route("/attendance/<int:att_id>/reject", methods=["POST"])
@login_required
@admin_required
def reject_attendance(att_id):
    att = Attendance.query.get_or_404(att_id)

    if att.status != "Pending":
        return "이미 처리되었습니다.", 400

    att.status = "Rejected"
    db.session.commit()

    return redirect(url_for("main.index"))


# ------------------- 외출 수정 -------------------
@bp.route("/attendance/<int:att_id>/edit", methods=["GET", "POST"])
@login_required
def edit_outing(att_id):
    att = Attendance.query.get_or_404(att_id)

    if att.user_id != current_user.id and current_user.role != "admin":
        abort(403)

    # 상태 체크
    if att.status != "Pending" and current_user.role != "admin":
        return "이미 처리된 외출은 수정할 수 없습니다.", 400

    if request.method == "POST":
        date_value = datetime.strptime(request.form["date"], "%Y-%m-%d").date()
        start_time = datetime.strptime(request.form["start_time"], "%H:%M").time()
        end_time = datetime.strptime(request.form["end_time"], "%H:%M").time()

        # ✅ 15분 체크
        if start_time.minute % 15 != 0 or end_time.minute % 15 != 0:
            flash("시간은 15분 단위로 입력해주세요.")
            return redirect(request.url)

        duration = int(
            (datetime.combine(date_value, end_time) -
             datetime.combine(date_value, start_time)
            ).total_seconds() // 60
        )

        if duration <= 0:
            flash("종료 시간은 시작 시간보다 이후여야 합니다.")
            return redirect(request.url)

        # 값 업데이트
        att.date = date_value
        att.start_time = start_time
        att.end_time = end_time
        att.duration_minutes = duration
        att.reason = request.form.get("reason")

        db.session.commit()

        return redirect(url_for("main.index"))

    return render_template("edit_outing.html", att=att)

# ------------------- 외출 삭제 -------------------
@bp.route("/attendance/<int:att_id>/delete", methods=["POST"])
@login_required
def delete_outing(att_id):
    att = Attendance.query.get_or_404(att_id)

    if att.user_id != current_user.id and current_user.role != "admin":
        abort(403)

    # 상태 체크
    if att.status != "Pending" and current_user.role != "admin":
        return "이미 처리된 외출은 수정할 수 없습니다.", 400

    db.session.delete(att)
    db.session.commit()

    return redirect(url_for("main.index"))


# ------------------- 공휴일 목록 -------------------
@bp.route("/holidays")
@login_required
@admin_required
def holiday_list():
    year = request.args.get("year", date.today().year, type=int)
    holidays = (
        PublicHoliday.query
        .filter(db.extract("year", PublicHoliday.date) == year)
        .order_by(PublicHoliday.date)
        .all()
    )
    return render_template("holiday_list.html", holidays=holidays, year=year, today=date.today())


# ------------------- 공휴일 추가 -------------------
@bp.route("/holidays/add", methods=["GET", "POST"])
@login_required
@admin_required
def add_holiday():
    if request.method == "POST":
        holiday_date = datetime.strptime(request.form["date"], "%Y-%m-%d").date()
        name = request.form["name"].strip()

        existing = PublicHoliday.query.filter_by(date=holiday_date).first()
        if existing:
            flash(f"{holiday_date}은 이미 '{existing.name}'으로 등록되어 있습니다.", "warning")
            return redirect(url_for("main.add_holiday"))

        db.session.add(PublicHoliday(
            date=holiday_date,
            name=name,
            created_by_id=current_user.id
        ))
        db.session.commit()
        flash(f"{name} ({holiday_date})이 등록되었습니다.", "success")
        return redirect(url_for("main.holiday_list"))

    return render_template("add_holiday.html")


# ------------------- 공휴일 삭제 -------------------
@bp.route("/holidays/<int:holiday_id>/delete", methods=["POST"])
@login_required
@admin_required
def delete_holiday(holiday_id):
    holiday = PublicHoliday.query.get_or_404(holiday_id)
    name = holiday.name
    holiday_date = holiday.date
    db.session.delete(holiday)
    db.session.commit()
    flash(f"{name} ({holiday_date})이 삭제되었습니다.", "success")
    return redirect(url_for("main.holiday_list"))

# ------------------- 캘린더 API -------------------
@bp.route("/api/leaves")
def api_leaves():
    start = request.args.get("start")
    end = request.args.get("end")

    start_date = datetime.fromisoformat(start).date()
    end_date = datetime.fromisoformat(end).date()

    events = []

    # ---------------- 휴가 ----------------
    for leave in Leave.query.filter(
        Leave.end_date >= start_date,
        Leave.start_date <= end_date
    ).all():
        color = "#f1c40f" if leave.status == "Pending" else "#2ecc71" if leave.status == "Approved" else "#e74c3c"

        if leave.half_day:
            label = "반차"
            icon = "🌓"
        else:
            label = "휴가"
            icon = "✈️"

        days = leave.days
            
        # ---------------- 휴가 ----------------
        events.append({
            "title": f"{icon} {leave.user.name}",
            "start": leave.start_date.isoformat(),
            "end": (leave.end_date + timedelta(days=1)).isoformat(),
            "color": color,
            "allDay": True,
            "extendedProps": {
                "leave_id": leave.id,        # ✅ 추가
                "user_id": leave.user_id,    # ✅ 추가
                "type": "휴가",
                "status": leave.status,
                "days": days,
                "period": f"{leave.start_date} ~ {leave.end_date}",
                "reason": leave.reason
            }
        })

    # ---------------- 근태 ----------------
    attendance_list = Attendance.query.all()  # ✅ status 필터 제거

    for att in attendance_list:
        if att.type == "late":
            # 🔒 지각: Approved만 + 권한 제한
            if att.status != "Approved":
                continue

            if current_user.role != "admin" and att.user_id != current_user.id:
                continue

            color = "#e67e22"
            label = "지각"

        elif att.type == "outing":
            # 👀 외출: Pending 포함 모두 표시
            label = "외출"

            if att.status == "Pending":
                color = "#95a5a6"  # 회색 (대기중)
            elif att.status == "Approved":
                color = "#3498db"  # 파랑
            else:
                color = "#e74c3c"  # 거절 등

        else:
            continue

        icon_map = {
            "지각": "⏰",
            "외출": "🏃",
        }

        # ---------------- 근태 ----------------
        events.append({
            "title": f"{icon_map.get(label, '')} {att.user.name} - {label}",
            "start": f"{att.date}",
            "color": color,
            "allDay": True,
            "extendedProps": {
                "att_id": att.id,            # ✅ 추가
                "user_id": att.user_id,      # ✅ 추가
                "type": label,
                "status": att.status,
                "duration": att.duration_minutes,
                "reason": att.reason
            }
        })

    # ---------------- 공휴일 ----------------
    for holiday in PublicHoliday.query.filter(
        PublicHoliday.date >= start_date,
        PublicHoliday.date <= end_date
    ).all():
        events.append({
            "title": f"🥂 {holiday.name}",
            "start": holiday.date.isoformat(),
            "end": (holiday.date + timedelta(days=1)).isoformat(),
            "color": "#c0392b",
            "allDay": True,
            "display": "background",
            "extendedProps": {
                "type": "공휴일",
                "name": holiday.name
            }
        })

    return jsonify(events)

# ------------------- Outlook 자동응답용 API -------------------
@bp.route("/api/vacation/tomorrow", methods=["GET"])
def api_vacation_tomorrow():

    # 내일 날짜
    target_date = date.today() + timedelta(days=1)

    # 내일 휴가 중인 사람 조회
    #
    # start_date <= 내일
    # end_date   >= 내일
    # status     == Approved
    #
    # 반차 여부는 사용하지 않음
    leaves = Leave.query.options(
        joinedload(Leave.user)
    ).filter(
        Leave.start_date <= target_date,
        Leave.end_date >= target_date,
        Leave.status == "Approved"
    ).all()

    employees = []

    # 같은 사람이 여러 휴가를 가지고 있을 경우 중복 방지
    added_user_ids = set()

    for leave in leaves:

        user = leave.user

        if user is None:
            continue

        # 비활성 사용자 제외
        if not user.is_active:
            continue

        # 이미 추가된 사용자면 건너뜀
        if user.id in added_user_ids:
            continue

        added_user_ids.add(user.id)

        employees.append({
            "name": user.name,
            "email": user.email
        })

    return jsonify({
        "date": target_date.isoformat(),
        "employees": employees
    })



# ==================================================
# Business Calendar
# ==================================================

def is_calendar_admin():
    return current_user.role in ("admin", "super_admin")


def can_manage_calendar_event(event):
    return (
        is_calendar_admin()
        or event.created_by == current_user.id
    )


def parse_calendar_date(value):
    if not value:
        return None

    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


def get_calendar_color(category_name):
    return {
        "입고": "#3498db",
        "출고": "#2ecc71",
        "통관": "#9b59b6",
        "마감": "#e74c3c",
        "미팅": "#f39c12",
        "기타": "#7f8c8d"
    }.get(category_name, "#7f8c8d")


def validate_assignee(value):
    if not value:
        return None, None

    try:
        user_id = int(value)
    except (TypeError, ValueError):
        return None, "담당자 정보가 올바르지 않습니다."

    user = db.session.get(User, user_id)

    if not user or not user.is_active:
        return None, "유효하지 않은 담당자입니다."

    return user_id, None


# --------------------------------------------------
# Calendar Page
# --------------------------------------------------

@bp.route("/calendar")
@login_required
def calendar():
    users = User.query.filter_by(
        is_active=True
    ).order_by(User.name).all()

    if is_calendar_admin():
        teams = Team.query.filter_by(
            is_active=True
        ).order_by(Team.name).all()
    else:
        # 실제 본인 소속 팀만 표시
        teams = [
            team for team in current_user.teams
            if team.is_active
        ]

        teams.sort(key=lambda team: team.name)

    # 공용이 본인 소속 팀에 있을 때만 기본 선택
    public_team = next(
        (team for team in teams if team.name == "공용"),
        None
    )

    # 공용이 없다면 첫 번째 소속 팀을 기본 선택
    default_team = public_team or (teams[0] if teams else None)

    return render_template(
        "calendar.html",
        users=users,
        teams=teams,
        categories=EventCategory.query.filter_by(
            is_active=True
        ).order_by(EventCategory.sort_order).all(),
        default_team_id=default_team.id if default_team else None
    )

# --------------------------------------------------
# Get Calendar Events
# --------------------------------------------------

@bp.route("/api/calendar/events")
@login_required
def calendar_events():

    start = request.args.get("start")
    end = request.args.get("end")

    start_date = parse_calendar_date(start[:10] if start else None)
    end_date = parse_calendar_date(end[:10] if end else None)

    if not start_date or not end_date or start_date >= end_date:
        return jsonify({"error": "Invalid date range"}), 400

    query = CalendarEvent.query.filter(
        CalendarEvent.start_date < end_date,
        CalendarEvent.end_date >= start_date
    )

    # 일반 직원은 소속 팀 일정만 조회
    if not is_calendar_admin():
        team_ids = [team.id for team in current_user.teams]

        if not team_ids:
            return jsonify([])

        query = query.filter(
            CalendarEvent.team_id.in_(team_ids)
        )

    events = query.order_by(
        CalendarEvent.start_date,
        CalendarEvent.id
    ).all()

    result = []

    for event in events:

        category_name = (
            event.event_category.name
            if event.event_category
            else "기타"
        )

        result.append({
            "id": event.id,
            "title": event.title,

            "start": event.start_date.isoformat(),

            # FullCalendar의 종료일은 exclusive
            "end": (
                event.end_date + timedelta(days=1)
            ).isoformat(),

            "allDay": True,
            "backgroundColor": get_calendar_color(category_name),

            "extendedProps": {
                "description": event.description or "",

                "team_id": event.team_id,
                "team_name": event.team.name if event.team else "",

                "category_id": event.category_id,
                "category": category_name,
                "category_name": category_name,
                "category_detail": event.category_detail or "",

                "customer": event.customer or "",

                "assigned_to": event.assigned_to,
                "assignee_name": (
                    event.assignee.name
                    if event.assignee else ""
                ),

                "created_by": event.created_by,
                "creator_name": (
                    event.creator.name
                    if event.creator else ""
                ),

                "status": event.status,
                "can_edit": can_manage_calendar_event(event)
            }
        })

    return jsonify(result)


# --------------------------------------------------
# Add Calendar Event
# --------------------------------------------------

@bp.route("/api/calendar/add", methods=["POST"])
@login_required
def add_calendar_event():

    data = request.get_json(silent=True) or {}

    title = (data.get("title") or "").strip()

    start_date = parse_calendar_date(data.get("start_date"))
    end_date = parse_calendar_date(data.get("end_date"))

    if not title or not start_date or not end_date:
        return jsonify({
            "success": False,
            "message": "제목, 시작일, 종료일은 필수입니다."
        }), 400

    if end_date < start_date:
        return jsonify({
            "success": False,
            "message": "종료일은 시작일보다 빠를 수 없습니다."
        }), 400

    try:
        team_id = int(data.get("team_id"))
        category_id = int(data.get("category_id"))
    except (TypeError, ValueError):
        return jsonify({
            "success": False,
            "message": "팀과 업무 구분을 선택해주세요."
        }), 400

    team = Team.query.filter_by(
        id=team_id,
        is_active=True
    ).first()

    category = EventCategory.query.filter_by(
        id=category_id,
        is_active=True
    ).first()

    if not team:
        return jsonify({
            "success": False,
            "message": "유효하지 않은 팀입니다."
        }), 400

    if not category:
        return jsonify({
            "success": False,
            "message": "유효하지 않은 업무 구분입니다."
        }), 400

    # 일반 직원은 본인이 소속된 팀에만 일정 등록 가능
    if not is_calendar_admin():
        if team_id not in [t.id for t in current_user.teams]:
            abort(403)

    assigned_to, error = validate_assignee(
        data.get("assigned_to")
    )

    if error:
        return jsonify({
            "success": False,
            "message": error
        }), 400

    category_detail = (
        data.get("category_detail") or ""
    ).strip()

    if category.name == "기타" and not category_detail:
        return jsonify({
            "success": False,
            "message": "기타 업무의 상세 내용을 입력해주세요."
        }), 400

    event = CalendarEvent(
        title=title,
        description=(data.get("description") or "").strip(),

        start_date=start_date,
        end_date=end_date,

        team_id=team_id,
        category_id=category_id,
        category_detail=category_detail,

        customer=(data.get("customer") or "").strip(),
        assigned_to=assigned_to,

        created_by=current_user.id,
        status="open"
    )

    db.session.add(event)
    db.session.commit()

    return jsonify({
        "success": True,
        "message": "일정이 등록되었습니다.",
        "id": event.id
    }), 201


# --------------------------------------------------
# Edit Calendar Event
# --------------------------------------------------

@bp.route("/api/calendar/edit/<int:event_id>", methods=["POST"])
@login_required
def edit_calendar_event(event_id):

    event = db.session.get(CalendarEvent, event_id)

    if not event:
        abort(404)

    if not can_manage_calendar_event(event):
        abort(403)

    data = request.get_json(silent=True) or {}

    title = (data.get("title") or "").strip()

    start_date = parse_calendar_date(data.get("start_date"))
    end_date = parse_calendar_date(data.get("end_date"))

    if not title or not start_date or not end_date:
        return jsonify({
            "success": False,
            "message": "제목, 시작일, 종료일은 필수입니다."
        }), 400

    if end_date < start_date:
        return jsonify({
            "success": False,
            "message": "종료일은 시작일보다 빠를 수 없습니다."
        }), 400

    try:
        team_id = int(data.get("team_id"))
        category_id = int(data.get("category_id"))
    except (TypeError, ValueError):
        return jsonify({
            "success": False,
            "message": "팀과 업무 구분을 선택해주세요."
        }), 400

    team = Team.query.filter_by(
        id=team_id,
        is_active=True
    ).first()

    category = EventCategory.query.filter_by(
        id=category_id,
        is_active=True
    ).first()

    if not team or not category:
        return jsonify({
            "success": False,
            "message": "유효하지 않은 팀 또는 업무 구분입니다."
        }), 400

    # 일반 직원은 본인이 소속된 팀으로만 변경 가능
    if not is_calendar_admin():
        if team_id not in [t.id for t in current_user.teams]:
            abort(403)

    status = data.get("status", event.status)

    if status not in ("open", "completed"):
        return jsonify({
            "success": False,
            "message": "잘못된 일정 상태입니다."
        }), 400

    assigned_to, error = validate_assignee(
        data.get("assigned_to")
    )

    if error:
        return jsonify({
            "success": False,
            "message": error
        }), 400

    category_detail = (
        data.get("category_detail") or ""
    ).strip()

    if category.name == "기타" and not category_detail:
        return jsonify({
            "success": False,
            "message": "기타 업무의 상세 내용을 입력해주세요."
        }), 400

    event.title = title
    event.description = (data.get("description") or "").strip()

    event.start_date = start_date
    event.end_date = end_date

    event.team_id = team_id
    event.category_id = category_id
    event.category_detail = category_detail

    event.customer = (data.get("customer") or "").strip()
    event.assigned_to = assigned_to
    event.status = status

    db.session.commit()

    return jsonify({
        "success": True,
        "message": "일정이 수정되었습니다."
    })


# --------------------------------------------------
# Delete Calendar Event
# --------------------------------------------------

@bp.route("/api/calendar/delete/<int:event_id>", methods=["POST"])
@login_required
def delete_calendar_event(event_id):

    event = db.session.get(CalendarEvent, event_id)

    if not event:
        abort(404)

    if not can_manage_calendar_event(event):
        abort(403)

    db.session.delete(event)
    db.session.commit()

    return jsonify({
        "success": True,
        "message": "일정이 삭제되었습니다."
    })
