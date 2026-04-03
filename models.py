# models.py - модели базы данных
from flask_sqlalchemy import SQLAlchemy
from datetime import datetime
import enum
from werkzeug.security import generate_password_hash, check_password_hash

db = SQLAlchemy()

class UserRole(enum.Enum):
    SUPER_ADMIN = "super_admin"  # 👑 Полный досту
    ADMIN = "admin"               # 👨‍💼 Управление, выпла
    MASTER = "master"              # 🔧 Только учёт рабо
    EMPLOYEE = "employee"          # 👤 Только себ

class OperationStatus(enum.Enum):
    PENDING = 'pending'
    REJECTED = 'rejected'

class User(db.Model):
    __tablename__ = 'users'
    
    id = db.Column(db.Integer, primary_key=True)
    telegram_id = db.Column(db.String(50), unique=True, nullable=False)
    username = db.Column(db.String(100))
    first_name = db.Column(db.String(100))
    last_name = db.Column(db.String(100))
    role = db.Column(db.Enum(UserRole), default=UserRole.EMPLOYEE)
    employee_id = db.Column(db.Integer, db.ForeignKey('employees.id'))
    created_at = db.Column(db.DateTime, default=datetime.now)
    last_login = db.Column(db.DateTime)

class Employee(db.Model):
    __tablename__ = 'employees'
    
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), nullable=False)
    position = db.Column(db.String(100))
    hourly_rate = db.Column(db.Float, default=0)
    telegram_id = db.Column(db.String(100), unique=True, nullable=True)
    phone = db.Column(db.String(20))
    
    # Поля для мастера
    login = db.Column(db.String(50), unique=True, nullable=True)
    password_hash = db.Column(db.String(200), nullable=True)
    master_id = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=True)
    
    is_active = db.Column(db.Boolean, default=True)
    
    # Связи
    operations = db.relationship('OperationLog', 
                                foreign_keys='OperationLog.employee_id',
                                backref='employee',
                                lazy=True)
    
    payments = db.relationship('Payment', 
                              foreign_keys='Payment.employee_id',
                              backref='employee', 
                              lazy=True)
    
    # Связь для подчинённых
    subordinates = db.relationship('Employee',
                                  backref=db.backref('master', remote_side=[id]),
                                  lazy=True)
    
    def set_password(self, password):
        self.password_hash = generate_password_hash(password)
    
    def check_password(self, password):
        if not self.password_hash:
            return False
        return check_password_hash(self.password_hash, password)

class OperationCategory(db.Model):
    __tablename__ = 'operation_categories'
    
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False, unique=True)
    description = db.Column(db.Text)
    is_active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=datetime.now)

class Operation(db.Model):
    __tablename__ = 'operations'
    
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), nullable=False)
    cost = db.Column(db.Float, nullable=False)
    description = db.Column(db.Text)
    category_id = db.Column(db.Integer, db.ForeignKey('operation_categories.id'))
    is_active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=datetime.now)

class OperationLog(db.Model):
    __tablename__ = 'operation_logs'
    
    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    operation_id = db.Column(db.Integer, db.ForeignKey('operations.id'))
    quantity = db.Column(db.Float, default=0)
    work_date = db.Column(db.Date, nullable=False)
    date = db.Column(db.DateTime, default=datetime.now)
    confirmed = db.Column(db.Boolean, default=False)
    is_hourly = db.Column(db.Boolean, default=False)
    hourly_hours = db.Column(db.Float)
    # 👇 КРИТИЧЕСКИ ВАЖНО: ТОЛЬКО ТАК, БЕЗ Enu
    status = db.Column(db.String(20), default='pending')
    created_by = db.Column(db.Integer, db.ForeignKey('users.id'))
    
    # Эти поля можно пока закомментировать, чтобы не мешали
    approved_by = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=True)
    approved_at = db.Column(db.DateTime, nullable=True)
    rejection_reason = db.Column(db.String(500), nullable=True)
             
class Payment(db.Model):
    __tablename__ = 'payments'
    
    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    amount = db.Column(db.Float, nullable=False)
    date = db.Column(db.Date, nullable=False)
    comment = db.Column(db.Text)
    payment_method = db.Column(db.String(50))
    created_at = db.Column(db.DateTime, default=datetime.now)

class DailySummary(db.Model):
    __tablename__ = 'daily_summaries'
    
    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    date = db.Column(db.Date, nullable=False)
    total_amount = db.Column(db.Float, default=0)
    total_operations = db.Column(db.Integer, default=0)
    hourly_hours = db.Column(db.Float, default=0)
    hourly_amount = db.Column(db.Float, default=0)
    operations_json = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.now)
    updated_at = db.Column(db.DateTime, default=datetime.now, onupdate=datetime.now)

class BonusType(enum.Enum):
    """Типы премий/штрафов"""
    BONUS = "bonus"        # Премия
    PENALTY = "penalty"    # Штраф/депремирование
    ADJUSTMENT = "adjustment"  # Корректировка

class BonusOperation(db.Model):
    """Премии и штрафы"""
    __tablename__ = 'bonus_operations'
    
    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)
    amount = db.Column(db.Float, nullable=False)  # Сумма (положительная или отрицательная)
    bonus_type = db.Column(db.String(20), nullable=False)
    reason = db.Column(db.String(500))  # Причина
    date = db.Column(db.Date, nullable=False)  # Дата начисления
    created_at = db.Column(db.DateTime, default=datetime.now)
    created_by = db.Column(db.Integer, db.ForeignKey('users.id'))
    comment = db.Column(db.String(500))
    
    # Связи
    employee = db.relationship('Employee', backref='bonus_operations')
    user = db.relationship('User', backref='created_bonuses')

class Notification(db.Model):
    """Уведомления для мастеров и админов"""
    __tablename__ = 'notifications'
    
    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey('employees.id'), nullable=False)  # Кому
    operation_id = db.Column(db.Integer, db.ForeignKey('operation_logs.id'), nullable=False)
    type = db.Column(db.String(50), nullable=False)  # 'pending', 'approved', 'rejected'
    message = db.Column(db.String(500))
    is_read = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.now)