# app/email.py
from flask_mail import Message
from .extensions import mail
from flask import render_template, current_app

def send_email(to, subject, body):
    msg = Message(
        subject=subject,
        recipients=[to],
        sender=current_app.config['MAIL_DEFAULT_SENDER'],
        body=body
    )
    mail.send(msg)