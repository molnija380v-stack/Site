# app.py - главный файл приложения
from flask import Flask, render_template, session, redirect, url_for, request, jsonify, flash
from flask_sqlalchemy import SQLAlchemy
from datetime import datetime, timedelta, date
from sqlalchemy import func
import config
import os
from functools import wraps

# Названия месяцев
month_names = ['Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь',
               'Июль', 'Август', 'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь']

# Инициализация приложения
app = Flask(__name__)
app.config['SECRET_KEY'] = config.SECRET_KEY
app.config['SQLALCHEMY_DATABASE_URI'] = f'sqlite:///{config.DATABASE_PATH}'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

# Импортируем db из models
from models import db, User, Employee, Operation, OperationLog, Payment, DailySummary, OperationCategory, UserRole, OperationStatus, Notification, BonusOperation

db.init_app(app)

# Импортируем утилиты
from utils import calculate_balance, get_period_dates, format_date, get_employee_by_telegram

# ==================== ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ ====================

# Декоратор для проверки авторизации и ролей в Flask
def login_required(role=None):
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            print(f"🔍 Декоратор: session = {dict(session)}")
            print(f"🔍 Декоратор: role required = {role}")
            
            if 'user_id' not in session and 'employee_id' not in session:
                flash('Пожалуйста, войдите в систему', 'warning')
                return redirect(url_for('login'))
            
            # Для обычных пользователей (админов)
            if 'user_id' in session:
                user = User.query.filter_by(telegram_id=session['user_id']).first()
                if not user:
                    session.clear()
                    flash('Пользователь не найден', 'danger')
                    return redirect(url_for('login'))
                
                if role:
                    user_role = user.role.value if hasattr(user.role, 'value') else user.role
                    if role == 'super_admin' and user_role != 'super_admin':
                        flash('Доступ запрещён', 'danger')
                        return redirect(url_for('dashboard'))
                    elif role == 'admin' and user_role not in ['super_admin', 'admin']:
                        flash('Доступ запрещён', 'danger')
                        return redirect(url_for('dashboard'))
                
                return f(user, *args, **kwargs)
            
            # Для сотрудников и мастеров
            elif 'employee_id' in session:
                employee = Employee.query.get(session['employee_id'])
                if not employee:
                    session.clear()
                    flash('Сотрудник не найден', 'danger')
                    return redirect(url_for('login'))
                
                # Проверяем роль
                if role:
                    if role == 'master' and session.get('role') != 'master':
                        flash('Доступ запрещён', 'danger')
                        return redirect(url_for('employee_dashboard'))
                    elif role == 'employee' and session.get('role') not in ['employee', 'master']:
                        flash('Доступ запрещён', 'danger')
                        return redirect(url_for('dashboard'))
                
                return f(employee, *args, **kwargs)
            
        return decorated_function
    return decorator

# ВРЕМЕННАЯ ФУНКЦИЯ ДЛЯ ПРОВЕРКИ
def check_auth(required_role=None):
    """Проверка авторизации и роли"""
    if 'user_id' not in session:
        return False
    
    user = User.query.filter_by(telegram_id=session['user_id']).first()
    if not user:
        session.clear()
        return False
    
    if required_role:
        user_role = user.role.value if hasattr(user.role, 'value') else user.role
        if required_role == 'super_admin' and user_role != 'super_admin':
            return False
        elif required_role == 'admin' and user_role not in ['super_admin', 'admin']:
            return False
    
    return user

# Добавить в app.py функцию, которая будет проверять "зависшие" операции

def check_pending_operations():
    """Проверка операций, которые долго висят без подтверждения"""
    with app.app_context():
        # Операции, которые висят больше 24 часов
        deadline = datetime.now() - timedelta(hours=24)
        
        old_pending = OperationLog.query.filter(
            OperationLog.status == 'pending',
            OperationLog.date < deadline
        ).all()
        
        for op in old_pending:
            # Находим всех админов
            admins = User.query.filter(User.role.in_(['super_admin', 'admin'])).all()
            
            for admin in admins:
                admin_employee = Employee.query.filter_by(telegram_id=admin.telegram_id).first()
                if admin_employee:
                    # Создаём уведомление админу
                    notification = Notification(
                        employee_id=admin_employee.id,
                        operation_id=op.id,
                        type='pending',
                        message=f'Операция ожидает подтверждения больше 24 часов (сотрудник {op.employee.name if op.employee else "неизвестно"})',
                        created_at=datetime.now()
                    )
                    db.session.add(notification)
            
            # Можно также отправить уведомление мастеру, что операция будет передана админу
            employee = Employee.query.get(op.employee_id)
            if employee and employee.master_id:
                notification = Notification(
                    employee_id=employee.master_id,
                    operation_id=op.id,
                    type='pending',
                    message=f'Операция не подтверждена более 24 часов и будет передана администратору',
                    created_at=datetime.now()
                )
                db.session.add(notification)
        
        db.session.commit()

# Запускать эту функцию можно через cron или отдельный поток
# Для простоты можно добавить вызов при каждом заходе мастера/админа

# ==================== СТРАНИЦА ВХОДА ====================

@app.route('/')
def index():
    """Главная страница - перенаправляет на вход или дашборд"""
    if 'user_id' in session:
        return redirect(url_for('dashboard'))
    return redirect(url_for('login'))

@app.route('/login', methods=['GET', 'POST'])
def login():
    """Вход в систему по логину и паролю"""
    error = None
    
    if request.method == 'POST':
        login = request.form.get('login')
        password = request.form.get('password')
        
        # Проверка супер-админа
        if login == config.SUPER_ADMIN_LOGIN and password == config.SUPER_ADMIN_PASSWORD:
            # Проверяем, есть ли пользователь в базе
            user = User.query.filter_by(telegram_id='super_admin').first()
            
            if not user:
                # Создаём супер-админа в базе
                user = User(
                    telegram_id='super_admin',
                    username='admin',
                    first_name='Супер',
                    last_name='Админ',
                    role=UserRole.SUPER_ADMIN
                )
                db.session.add(user)
                db.session.commit()
            
            session['user_id'] = user.telegram_id
            session['role'] = 'super_admin'
            flash('Добро пожаловать, Супер-Админ!', 'success')
            return redirect(url_for('dashboard'))
        
        # Проверка обычных пользователей по telegram_id в базе
        user = User.query.filter_by(telegram_id=login).first()
        
        if user:
            # Для простоты используем telegram_id как пароль
            if password == login:
                session['user_id'] = user.telegram_id
                user_role = user.role.value if hasattr(user.role, 'value') else user.role
                session['role'] = user_role
                
                # Обновляем время входа
                user.last_login = datetime.now()
                db.session.commit()
                
                flash('Вход выполнен успешно!', 'success')
                return redirect(url_for('dashboard'))
        
        error = 'Неверный логин или пароль'
    
    return render_template('login.html', error=error)

@app.route('/login/employee', methods=['POST'])
def login_employee():
    """Вход для сотрудников по логину/паролю"""
    login = request.form.get('login')
    password = request.form.get('password')
    
    print(f"🔍 Попытка входа сотрудника: {login}")
    
    # Ищем сотрудника по логину
    employee = Employee.query.filter_by(login=login).first()
    
    if employee and employee.check_password(password):
        # Очищаем старую сессию
        session.clear()
        
        # Определяем роль (мастер или обычный сотрудник)
        # Мастер - это сотрудник, у которого есть подчинённые
        has_subordinates = Employee.query.filter_by(master_id=employee.id).count() > 0
        role = 'master' if has_subordinates else 'employee'
        
        # Устанавливаем новую сессию
        session['employee_id'] = employee.id
        session['role'] = role
        session['login'] = employee.login
        session['employee_name'] = employee.name
        
        print(f"✅ {role} вошёл: {employee.name}, ID: {employee.id}")
        print(f"🔍 Сессия после входа: {dict(session)}")
        
        flash(f'Добро пожаловать, {employee.name}!', 'success')
        
        # Перенаправляем в зависимости от роли
        if role == 'master':
            return redirect(url_for('master_dashboard'))
        else:
            return redirect(url_for('employee_dashboard'))
    
    print(f"❌ Ошибка входа: {login}")
    flash('Неверный логин или пароль', 'danger')
    return redirect(url_for('login'))

@app.route('/logout')
def logout():
    """Выход из системы"""
    session.clear()
    flash('Вы вышли из системы', 'info')
    return redirect(url_for('login'))

# ==================== ДАШБОРДЫ ====================

@app.route('/dashboard')
def dashboard():
    """Перенаправление на соответствующий дашборд"""
    # Проверяем, может это сотрудник?
    if 'employee_id' in session:
        return redirect(url_for('employee_dashboard'))
    
    user = check_auth()
    if not user:
        return redirect(url_for('login'))
    
    user_role = user.role.value if hasattr(user.role, 'value') else user.role
    
    if user_role == 'super_admin':
        return redirect(url_for('super_admin_dashboard'))
    elif user_role == 'admin':
        return redirect(url_for('admin_dashboard'))
    else:
        return redirect(url_for('employee_dashboard'))

@app.route('/super-admin')
def super_admin_dashboard():
    """Дашборд супер-админа"""
    user = check_auth('super_admin')
    if not user:
        return redirect(url_for('login'))
    
    # Общая сумма всех выплат
    from sqlalchemy import func
    total_payments = db.session.query(func.sum(Payment.amount)).scalar() or 0
    
    # Количество пользователей
    users_count = User.query.count()
    
    # Статистика
    stats = {
        'employees': Employee.query.filter_by(is_active=True).count(),
        'operations': Operation.query.count(),
        'logs_today': OperationLog.query.filter(
            OperationLog.work_date == date.today()
        ).count(),
        'users': users_count,
        'total_payments': total_payments
    }
    
    # Сотрудники с балансами
    employees = Employee.query.filter_by(is_active=True).all()
    employees_with_balance = []
    total_balance = 0
    
    for emp in employees:
        balance = calculate_balance(emp.id)
        employees_with_balance.append({
            'employee': emp,
            'balance': balance
        })
        total_balance += balance['balance']
    
    # Последние операции - обогащаем данными
    recent_ops_raw = OperationLog.query.order_by(OperationLog.date.desc()).limit(10).all()
    recent_ops = []
    
    for op in recent_ops_raw:
        op_data = {
            'id': op.id,
            'work_date': op.work_date,
            'employee': op.employee,
            'is_hourly': op.is_hourly,
            'hourly_hours': op.hourly_hours,
            'quantity': op.quantity,
            'operation': None
        }
        
        # Получаем операцию, если есть
        if op.operation_id and not op.is_hourly:
            op_data['operation'] = Operation.query.get(op.operation_id)
        
        # Рассчитываем сумму
        if op.is_hourly:
            op_data['amount'] = (op.hourly_hours or 0) * (op.employee.hourly_rate or 0)
        elif op_data['operation']:
            op_data['amount'] = (op.quantity or 0) * (op_data['operation'].cost or 0)
        else:
            op_data['amount'] = 0
        
        recent_ops.append(op_data)
    
    return render_template('dashboard/super_admin.html', 
                         user=user, 
                         stats=stats, 
                         recent_ops=recent_ops,
                         employees=employees_with_balance,
                         total_balance=total_balance)

@app.route('/admin')
def admin_dashboard():
    """Дашборд админа"""
    user = check_auth('admin')
    if not user:
        return redirect(url_for('login'))
    
    # Статистика
    stats = {
        'employees': Employee.query.filter_by(is_active=True).count(),
        'operations': Operation.query.count(),
        'logs_today': OperationLog.query.filter(
            OperationLog.work_date == date.today()
        ).count(),
    }
    
    # Сотрудники с балансами
    employees = Employee.query.filter_by(is_active=True).all()
    employees_with_balance = []
    total_balance = 0
    
    for emp in employees:
        balance = calculate_balance(emp.id)
        employees_with_balance.append({
            'employee': emp,
            'balance': balance
        })
        total_balance += balance['balance']
    
    return render_template(
        'dashboard/admin.html',
        user=user,
        stats=stats,
        employees=employees_with_balance,
        total_balance=total_balance
    )

@app.route('/employee')
@login_required(role='employee')
def employee_dashboard(user):
    """Дашборд сотрудника"""
    # user - это объект Employee (благодаря декоратору)
    employee = user  # Переименуем для ясности
    
    # Обновляем имя в сессии
    session['employee_name'] = employee.name
    
    # Получаем последние 10 операций сотрудника
    from models import OperationLog, Operation
    from utils import calculate_balance
    
    operations = db.session.query(
        OperationLog, 
        Operation.name.label('operation_name'),
        Operation.cost.label('operation_cost')
    ).outerjoin(
        Operation, OperationLog.operation_id == Operation.id
    ).filter(
        OperationLog.employee_id == employee.id
    ).order_by(
        OperationLog.work_date.desc()
    ).limit(10).all()
    
    # Преобразуем для шаблона
    operations_list = []
    for op, op_name, op_cost in operations:
        if op.is_hourly:
            amount = (op.hourly_hours or 0) * (employee.hourly_rate or 0)
        else:
            amount = (op.quantity or 0) * (op_cost or 0)
        
        operations_list.append({
            'work_date': op.work_date,
            'is_hourly': op.is_hourly,
            'quantity': op.quantity,
            'hourly_hours': op.hourly_hours,
            'amount': amount,
            'operation': type('obj', (), {'name': op_name, 'cost': op_cost}) if not op.is_hourly else None
        })
    
    # Баланс
    balance = calculate_balance(employee.id)
    
    return render_template('dashboard/employee.html',
                         employee=employee,
                         operations=operations_list,
                         balance=balance)

@app.route('/master')
@login_required(role='master')
def master_dashboard(master):
    """Дашборд мастера"""
    # master - это объект Employee (благодаря декоратору)
    
    # Находим всех сотрудников, у которых master_id = master.id
    my_employees = Employee.query.filter_by(master_id=master.id, is_active=True).all()
    
    # Получаем последние операции сотрудников мастера
    from models import OperationLog, Operation
    from utils import calculate_balance
    
    # Статистика
    stats = {
        'employees_count': len(my_employees),
        'operations_today': 0,
        'total_earned_today': 0,
        'total_balance': 0
    }
    
    # Собираем данные по сотрудникам
    employees_data = []
    today = date.today()
    
    for emp in my_employees:
        # Баланс сотрудника
        balance = calculate_balance(emp.id)
        stats['total_balance'] += balance['balance']
        
        # Операции за сегодня
        today_ops = OperationLog.query.filter(
            OperationLog.employee_id == emp.id,
            OperationLog.work_date == today,
            OperationLog.confirmed == 1
        ).count()
        stats['operations_today'] += today_ops
        
        # Сумма за сегодня
        today_sum = 0
        today_operations = OperationLog.query.filter(
            OperationLog.employee_id == emp.id,
            OperationLog.work_date == today,
            OperationLog.confirmed == 1
        ).all()
        
        for op in today_operations:
            if op.is_hourly:
                today_sum += (op.hourly_hours or 0) * (emp.hourly_rate or 0)
            else:
                operation = Operation.query.get(op.operation_id)
                if operation:
                    today_sum += (op.quantity or 0) * (operation.cost or 0)
        
        stats['total_earned_today'] += today_sum
        
        employees_data.append({
            'employee': emp,
            'balance': balance,
            'today_ops': today_ops,
            'today_sum': today_sum
        })
    
    # Последние 20 операций всех подчинённых
    recent_ops = OperationLog.query.filter(
        OperationLog.employee_id.in_([emp.id for emp in my_employees])
    ).order_by(
        OperationLog.work_date.desc(),
        OperationLog.date.desc()
    ).limit(20).all()
    
    # Обогащаем операции данными
    operations_list = []
    for op in recent_ops:
        employee = next((e for e in my_employees if e.id == op.employee_id), None)
        if not employee:
            continue
            
        if op.is_hourly:
            amount = (op.hourly_hours or 0) * (employee.hourly_rate or 0)
            op_data = {
                'id': op.id,
                'date': op.work_date,
                'employee_name': employee.name,
                'type': 'Почасовая',
                'description': f'{op.hourly_hours} ч',
                'amount': amount
            }
        else:
            operation = Operation.query.get(op.operation_id)
            if operation:
                amount = (op.quantity or 0) * (operation.cost or 0)
                op_data = {
                    'id': op.id,
                    'date': op.work_date,
                    'employee_name': employee.name,
                    'type': 'Сдельная',
                    'description': f'{operation.name} x{op.quantity}',
                    'amount': amount
                }
            else:
                continue
        
        operations_list.append(op_data)
    
    return render_template('dashboard/master.html',
                         master=master,
                         employees=employees_data,
                         operations=operations_list,
                         stats=stats)

# ==================== ЭКСПОРТ В EXCEL ====================

from flask import send_file
import io
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from datetime import datetime

def create_excel_style(worksheet):
    """Применяет стили к Excel-файлу"""
    # Заголовок
    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill(start_color="4472C4", end_color="4472C4", fill_type="solid")
    header_alignment = Alignment(horizontal="center", vertical="center")
    
    # Границы
    thin_border = Border(
        left=Side(style='thin'),
        right=Side(style='thin'),
        top=Side(style='thin'),
        bottom=Side(style='thin')
    )
    
    return header_font, header_fill, header_alignment, thin_border


@app.route('/export/employees')
@login_required()
def export_employees(user):
    """Экспорт списка сотрудников в Excel"""
    if session['role'] == 'employee':
        return redirect(url_for('dashboard'))
    
    from models import Employee
    from utils import calculate_balance
    
    # Создаем Excel файл
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Сотрудники"
    
    # Стили
    header_font, header_fill, header_alignment, thin_border = create_excel_style(ws)
    
    # Заголовки
    headers = ['ID', 'ФИО', 'Должность', 'Ставка (₽/ч)', 'Telegram ID', 'Телефон', 'Заработано', 'Выплачено', 'Баланс']
    for col, header in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col)
        cell.value = header
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = header_alignment
        cell.border = thin_border
    
    # Данные
    employees = Employee.query.filter_by(is_active=True).all()
    for row, emp in enumerate(employees, 2):
        balance = calculate_balance(emp.id)
        
        ws.cell(row=row, column=1).value = emp.id
        ws.cell(row=row, column=2).value = emp.name
        ws.cell(row=row, column=3).value = emp.position or ''
        ws.cell(row=row, column=4).value = float(emp.hourly_rate or 0)
        ws.cell(row=row, column=5).value = emp.telegram_id or ''
        ws.cell(row=row, column=6).value = emp.phone or ''
        ws.cell(row=row, column=7).value = float(balance['earned'])
        ws.cell(row=row, column=8).value = float(balance['paid'])
        ws.cell(row=row, column=9).value = float(balance['balance'])
        
        # Применяем границы
        for col in range(1, 10):
            ws.cell(row=row, column=col).border = thin_border
    
    # Настраиваем ширину колонок
    column_widths = [10, 30, 20, 15, 20, 15, 15, 15, 15]
    for i, width in enumerate(column_widths, 1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = width
    
    # Сохраняем в память
    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    
    # Отправляем файл
    filename = f"employees_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    return send_file(
        output,
        as_attachment=True,
        download_name=filename,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )


@app.route('/export/reports/month/<int:year>/<int:month>')
@login_required()
def export_month_report(user, year, month):  # ← ДОБАВЛЯЕМ user В НАЧАЛО
    """Экспорт отчёта за месяц в Excel"""
    if session['role'] == 'employee':
        return redirect(url_for('dashboard'))
    
    from models import Employee, OperationLog, Payment, Operation
    from datetime import datetime
    
    # Создаем Excel файл
    wb = openpyxl.Workbook()
    
    # Лист с операциями
    ws1 = wb.active
    ws1.title = "Операции"
    
    # Стили
    header_font, header_fill, header_alignment, thin_border = create_excel_style(ws1)
    
    # Заголовки для операций
    headers = ['Дата', 'Сотрудник', 'Тип', 'Операция', 'Количество', 'Часы', 'Сумма']
    for col, header in enumerate(headers, 1):
        cell = ws1.cell(row=1, column=col)
        cell.value = header
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = header_alignment
        cell.border = thin_border
    
    # Получаем данные за месяц
    start_date = datetime(year, month, 1)
    if month == 12:
        end_date = datetime(year + 1, 1, 1)
    else:
        end_date = datetime(year, month + 1, 1)
    
    operations = OperationLog.query.filter(
        OperationLog.work_date >= start_date,
        OperationLog.work_date < end_date,
        OperationLog.confirmed == 1
    ).order_by(OperationLog.work_date).all()
    
    # Заполняем операции
    total_sum = 0
    for row, op in enumerate(operations, 2):
        employee = Employee.query.get(op.employee_id)
        
        ws1.cell(row=row, column=1).value = op.work_date.strftime('%d.%m.%Y')
        ws1.cell(row=row, column=2).value = employee.name if employee else 'Неизвестно'
        
        if op.is_hourly:
            ws1.cell(row=row, column=3).value = 'Почасовая'
            ws1.cell(row=row, column=4).value = '-'
            ws1.cell(row=row, column=5).value = '-'
            ws1.cell(row=row, column=6).value = float(op.hourly_hours or 0)
            amount = (op.hourly_hours or 0) * (employee.hourly_rate or 0)
        else:
            ws1.cell(row=row, column=3).value = 'Сдельная'
            operation = Operation.query.get(op.operation_id)
            ws1.cell(row=row, column=4).value = operation.name if operation else 'Неизвестно'
            ws1.cell(row=row, column=5).value = float(op.quantity or 0)
            ws1.cell(row=row, column=6).value = '-'
            amount = (op.quantity or 0) * (operation.cost if operation else 0)
        
        ws1.cell(row=row, column=7).value = float(amount)
        total_sum += amount
        
        # Применяем границы
        for col in range(1, 8):
            ws1.cell(row=row, column=col).border = thin_border
    
    # Итоговая строка
    row = len(operations) + 2
    ws1.cell(row=row, column=6).value = "ИТОГО:"
    ws1.cell(row=row, column=6).font = Font(bold=True)
    ws1.cell(row=row, column=7).value = float(total_sum)
    ws1.cell(row=row, column=7).font = Font(bold=True)
    
    # Настраиваем ширину колонок
    column_widths = [12, 25, 12, 25, 12, 12, 15]
    for i, width in enumerate(column_widths, 1):
        ws1.column_dimensions[openpyxl.utils.get_column_letter(i)].width = width
    
    # Лист с выплатами
    ws2 = wb.create_sheet("Выплаты")
    
    # Заголовки для выплат
    headers2 = ['Дата', 'Сотрудник', 'Сумма', 'Способ', 'Комментарий']
    for col, header in enumerate(headers2, 1):
        cell = ws2.cell(row=1, column=col)
        cell.value = header
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = header_alignment
        cell.border = thin_border
    
    # Получаем выплаты за месяц
    payments = Payment.query.filter(
        Payment.date >= start_date,
        Payment.date < end_date
    ).order_by(Payment.date).all()
    
    total_payments = 0
    for row, payment in enumerate(payments, 2):
        employee = Employee.query.get(payment.employee_id)
        
        ws2.cell(row=row, column=1).value = payment.date.strftime('%d.%m.%Y')
        ws2.cell(row=row, column=2).value = employee.name if employee else 'Неизвестно'
        ws2.cell(row=row, column=3).value = float(payment.amount)
        ws2.cell(row=row, column=4).value = payment.payment_method or ''
        ws2.cell(row=row, column=5).value = payment.comment or ''
        
        total_payments += payment.amount
        
        for col in range(1, 6):
            ws2.cell(row=row, column=col).border = thin_border
    
    # Итоговая строка
    row = len(payments) + 2
    ws2.cell(row=row, column=2).value = "ИТОГО:"
    ws2.cell(row=row, column=2).font = Font(bold=True)
    ws2.cell(row=row, column=3).value = float(total_payments)
    ws2.cell(row=row, column=3).font = Font(bold=True)
    
    # Настраиваем ширину колонок
    column_widths2 = [12, 25, 15, 15, 30]
    for i, width in enumerate(column_widths2, 1):
        ws2.column_dimensions[openpyxl.utils.get_column_letter(i)].width = width
    
    # Сохраняем в память
    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    
    # Отправляем файл
    month_names = ['Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь',
                   'Июль', 'Август', 'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь']
    filename = f"report_{month_names[month-1]}_{year}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    return send_file(
        output,
        as_attachment=True,
        download_name=filename,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    

@app.route('/export/reports/period')
@login_required()
def export_period_report(user):
    """Экспорт отчёта за произвольный период в Excel"""
    if session['role'] == 'employee':
        return redirect(url_for('dashboard'))
    
    from models import Employee, OperationLog, Payment, Operation
    from datetime import datetime
    
    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')
    
    if not start_date or not end_date:
        flash('Укажите период', 'warning')
        return redirect(url_for('reports_period'))
    
    start = datetime.strptime(start_date, '%Y-%m-%d').date()
    end = datetime.strptime(end_date, '%Y-%m-%d').date()
    
    # Создаем Excel файл
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Отчёт за период"
    
    # Стили
    header_font, header_fill, header_alignment, thin_border = create_excel_style(ws)
    
    # Заголовки
    headers = ['Дата', 'Сотрудник', 'Тип', 'Операция', 'Количество', 'Часы', 'Сумма']
    for col, header in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col)
        cell.value = header
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = header_alignment
        cell.border = thin_border
    
    # Получаем операции за период
    operations = OperationLog.query.filter(
        OperationLog.work_date.between(start, end),
        OperationLog.confirmed == 1
    ).order_by(OperationLog.work_date).all()
    
    total_sum = 0
    for row, op in enumerate(operations, 2):
        employee = Employee.query.get(op.employee_id)
        
        ws.cell(row=row, column=1).value = op.work_date.strftime('%d.%m.%Y')
        ws.cell(row=row, column=2).value = employee.name if employee else 'Неизвестно'
        
        if op.is_hourly:
            ws.cell(row=row, column=3).value = 'Почасовая'
            ws.cell(row=row, column=4).value = '-'
            ws.cell(row=row, column=5).value = '-'
            ws.cell(row=row, column=6).value = float(op.hourly_hours or 0)
            amount = (op.hourly_hours or 0) * (employee.hourly_rate or 0)
        else:
            ws.cell(row=row, column=3).value = 'Сдельная'
            operation = Operation.query.get(op.operation_id)
            ws.cell(row=row, column=4).value = operation.name if operation else 'Неизвестно'
            ws.cell(row=row, column=5).value = float(op.quantity or 0)
            ws.cell(row=row, column=6).value = '-'
            amount = (op.quantity or 0) * (operation.cost if operation else 0)
        
        ws.cell(row=row, column=7).value = float(amount)
        total_sum += amount
        
        for col in range(1, 8):
            ws.cell(row=row, column=col).border = thin_border
    
    # Итоговая строка
    row = len(operations) + 2
    ws.cell(row=row, column=6).value = "ИТОГО:"
    ws.cell(row=row, column=6).font = Font(bold=True)
    ws.cell(row=row, column=7).value = float(total_sum)
    ws.cell(row=row, column=7).font = Font(bold=True)
    
    # Настраиваем ширину колонок
    column_widths = [12, 25, 12, 25, 12, 12, 15]
    for i, width in enumerate(column_widths, 1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = width
    
    # Сохраняем в память
    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    
    # Отправляем файл
    filename = f"report_{start_date}_to_{end_date}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    return send_file(
        output,
        as_attachment=True,
        download_name=filename,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )

# ==================== УПРАВЛЕНИЕ СОТРУДНИКАМИ ====================

@app.route('/employees/edit/<int:employee_id>', methods=['GET', 'POST'])
def employees_edit(employee_id):
    """Редактирование сотрудника"""
    user = check_auth('admin')
    if not user:
        return redirect(url_for('login'))
    
    employee = Employee.query.get_or_404(employee_id)
    
    if request.method == 'POST':
        # Обновляем данные сотрудника
        employee.name = request.form.get('name')
        employee.position = request.form.get('position')
        employee.hourly_rate = float(request.form.get('hourly_rate', 0))
        employee.telegram_id = request.form.get('telegram_id') or None
        employee.phone = request.form.get('phone') or None
        
        db.session.commit()
        flash('Сотрудник обновлён', 'success')
        return redirect(url_for('employees_list'))
    
    return render_template('employees/edit.html', employee=employee)
    
@app.route('/employees')
def employees_list():
    """Список сотрудников"""
    user = check_auth('admin')
    if not user:
        return redirect(url_for('login'))
    
    employees = Employee.query.filter_by(is_active=True).all()

    # Добавляем баланс каждому сотруднику
    from utils import calculate_balance
    for emp in employees:
        emp.balance = calculate_balance(emp.id)['balance']

    return render_template('employees/list.html', employees=employees)

@app.route('/employees/add', methods=['GET', 'POST'])
@login_required()
def employees_add(user):
    """Добавление сотрудника"""
    
    # Проверяем права
    if session['role'] not in ['super_admin', 'admin', 'master']:
        flash('Доступ запрещён', 'danger')
        return redirect(url_for('dashboard'))
    
    if request.method == 'POST':
        name = request.form.get('name')
        position = request.form.get('position')
        hourly_rate = float(request.form.get('hourly_rate', 0))
        telegram_id = request.form.get('telegram_id') or None
        phone = request.form.get('phone') or None
        
        employee = Employee(
            name=name,
            position=position,
            hourly_rate=hourly_rate,
            telegram_id=telegram_id,
            phone=phone,
            is_active=True
        )
        
        # Если добавляет мастер - новый сотрудник автоматически привязывается к нему
        if session['role'] == 'master':
            employee.master_id = user.id
        
        db.session.add(employee)
        db.session.commit()
        
        flash(f'Сотрудник {name} добавлен', 'success')
        
        # Мастера возвращаем на его дашборд
        if session['role'] == 'master':
            return redirect(url_for('master_dashboard'))
        else:
            return redirect(url_for('employees_list'))
    
    return render_template('employees/add.html', role=session['role'])

@app.route('/employees/reset-balance/<int:employee_id>', methods=['POST'])
@login_required()
def reset_employee_balance(user, employee_id):
    """Обнуление баланса одного сотрудника"""
    if session['role'] not in ['super_admin', 'admin']:
        flash('Доступ запрещён', 'danger')
        return redirect(url_for('dashboard'))
    
    from models import Payment
    from utils import calculate_balance
    
    employee = Employee.query.get_or_404(employee_id)
    balance = calculate_balance(employee.id)
    
    if balance['balance'] <= 0:
        flash(f'У сотрудника {employee.name} нулевой баланс', 'warning')
        return redirect(url_for('employees_list'))
    
    # Создаём выплату на всю сумму баланса
    payment = Payment(
        employee_id=employee.id,
        user_id=user.id,
        amount=balance['balance'],
        date=datetime.now().date(),
        comment=f"Обнуление баланса (выплата всего долга)",
        payment_method='cash'
    )
    db.session.add(payment)
    db.session.commit()
    
    flash(f'Баланс сотрудника {employee.name} обнулён. Выплачено {balance["balance"]:.2f} ₽', 'success')
    return redirect(url_for('employees_list'))


@app.route('/employees/reset-balance-bulk', methods=['POST'])
@login_required()
def reset_balance_bulk(user):
    """Обнуление баланса нескольких сотрудников"""
    if session['role'] not in ['super_admin', 'admin']:
        flash('Доступ запрещён', 'danger')
        return redirect(url_for('dashboard'))
    
    from models import Payment
    from utils import calculate_balance
    
    employee_ids = request.form.getlist('employee_ids')
    if not employee_ids:
        flash('Не выбраны сотрудники', 'warning')
        return redirect(url_for('employees_list'))
    
    payments_created = 0
    total_amount = 0
    
    for emp_id in employee_ids:
        employee = Employee.query.get(emp_id)
        if not employee:
            continue
            
        balance = calculate_balance(employee.id)
        if balance['balance'] <= 0:
            continue
        
        payment = Payment(
            employee_id=employee.id,
            user_id=user.id,
            amount=balance['balance'],
            date=datetime.now().date(),
            comment=f"Массовое обнуление баланса",
            payment_method='cash'
        )
        db.session.add(payment)
        payments_created += 1
        total_amount += balance['balance']
    
    db.session.commit()
    
    flash(f'Обнулено балансов: {payments_created}, всего выплачено: {total_amount:.2f} ₽', 'success')
    return redirect(url_for('employees_list'))


@app.route('/employees/reset-all-balances', methods=['POST'])
@login_required()
def reset_all_balances(user):
    """Обнуление баланса всех сотрудников"""
    if session['role'] not in ['super_admin', 'admin']:
        flash('Доступ запрещён', 'danger')
        return redirect(url_for('dashboard'))
    
    from models import Payment, Employee
    from utils import calculate_balance
    
    employees = Employee.query.filter_by(is_active=True).all()
    payments_created = 0
    total_amount = 0
    
    for employee in employees:
        balance = calculate_balance(employee.id)
        if balance['balance'] <= 0:
            continue
        
        payment = Payment(
            employee_id=employee.id,
            user_id=user.id,
            amount=balance['balance'],
            date=datetime.now().date(),
            comment=f"Массовое обнуление всех балансов",
            payment_method='cash'
        )
        db.session.add(payment)
        payments_created += 1
        total_amount += balance['balance']
    
    db.session.commit()
    
    flash(f'Обнулено балансов: {payments_created}, всего выплачено: {total_amount:.2f} ₽', 'success')
    return redirect(url_for('employees_list'))

@app.route('/employees/<int:employee_id>')
def employees_view(employee_id):
    """Просмотр сотрудника"""
    user = check_auth('admin')
    if not user:
        return redirect(url_for('login'))
    
    employee = Employee.query.get_or_404(employee_id)
    
    # Получаем операции сотрудника с JOIN, чтобы получить данные операции
    operations = db.session.query(
        OperationLog, 
        Operation.name.label('operation_name'),
        Operation.cost.label('operation_cost')
    ).outerjoin(
        Operation, OperationLog.operation_id == Operation.id
    ).filter(
        OperationLog.employee_id == employee_id
    ).order_by(
        OperationLog.work_date.desc()
    ).limit(20).all()
    
    # Преобразуем результат в удобный формат
    operations_list = []
    for op, op_name, op_cost in operations:
        op_data = {
            'id': op.id,
            'work_date': op.work_date,
            'is_hourly': op.is_hourly,
            'quantity': op.quantity,
            'hourly_hours': op.hourly_hours,
            'operation_name': op_name if not op.is_hourly else 'Почасовая работа',
            'amount': 0
        }
        
        if op.is_hourly:
            op_data['amount'] = (op.hourly_hours or 0) * (employee.hourly_rate or 0)
        else:
            op_data['amount'] = (op.quantity or 0) * (op_cost or 0)
        
        operations_list.append(op_data)
    
    # Рассчитываем баланс
    from utils import calculate_balance
    balance = calculate_balance(employee_id)
    
    return render_template(
        'employees/view.html',
        employee=employee,
        operations=operations_list,
        balance=balance
    )

@app.route('/employees/manage-login')
@login_required()
def manage_employee_login(user):
    """Управление логинами сотрудников"""
    if session['role'] not in ['super_admin', 'admin']:
        flash('Доступ запрещён', 'danger')
        return redirect(url_for('dashboard'))
    
    from models import Employee
    employees = Employee.query.filter_by(is_active=True).all()
    return render_template('employees/manage_login.html', employees=employees)


@app.route('/employees/set-login', methods=['POST'])
@login_required()
def employee_set_login(user):
    """Установка логина сотрудника"""
    if session['role'] not in ['super_admin', 'admin']:
        flash('Доступ запрещён', 'danger')
        return redirect(url_for('dashboard'))
    
    from models import Employee
    
    employee_id = request.form.get('employee_id')
    login = request.form.get('login')
    
    if not employee_id or not login:
        flash('Не указаны данные', 'danger')
        return redirect(url_for('manage_employee_login'))
    
    # Проверяем уникальность логина
    existing = Employee.query.filter_by(login=login).first()
    if existing and existing.id != int(employee_id):
        flash(f'Логин "{login}" уже занят сотрудником {existing.name}', 'danger')
        return redirect(url_for('manage_employee_login'))
    
    employee = Employee.query.get(employee_id)
    if employee:
        employee.login = login
        db.session.commit()
        flash(f'Логин для {employee.name} установлен: {login}', 'success')
    else:
        flash('Сотрудник не найден', 'danger')
    
    return redirect(url_for('manage_employee_login'))


@app.route('/employees/set-password', methods=['POST'])
@login_required()
def employee_set_password(user):
    """Установка пароля сотрудника"""
    if session['role'] not in ['super_admin', 'admin']:
        flash('Доступ запрещён', 'danger')
        return redirect(url_for('dashboard'))
    
    from models import Employee
    
    employee_id = request.form.get('employee_id')
    password = request.form.get('password')
    password_confirm = request.form.get('password_confirm')
    
    if not employee_id or not password:
        flash('Не указаны данные', 'danger')
        return redirect(url_for('manage_employee_login'))
    
    if password != password_confirm:
        flash('Пароли не совпадают', 'danger')
        return redirect(url_for('manage_employee_login'))
    
    if len(password) < 4:
        flash('Пароль должен быть минимум 4 символа', 'danger')
        return redirect(url_for('manage_employee_login'))
    
    employee = Employee.query.get(employee_id)
    if employee:
        employee.set_password(password)
        db.session.commit()
        flash(f'Пароль для {employee.name} установлен', 'success')
    else:
        flash('Сотрудник не найден', 'danger')
    
    return redirect(url_for('manage_employee_login'))


@app.route('/employees/set-master', methods=['POST'])
@login_required()
def employee_set_master(user):
    """Назначение мастера для сотрудника"""
    if session['role'] not in ['super_admin', 'admin']:
        flash('Доступ запрещён', 'danger')
        return redirect(url_for('dashboard'))
    
    from models import Employee
    
    employee_id = request.form.get('employee_id')
    master_id = request.form.get('master_id')
    
    if not employee_id:
        flash('Не указаны данные', 'danger')
        return redirect(url_for('manage_employee_login'))
    
    employee = Employee.query.get(employee_id)
    if not employee:
        flash('Сотрудник не найден', 'danger')
        return redirect(url_for('manage_employee_login'))
    
    # Если master_id пустой, сбрасываем мастера
    if not master_id:
        employee.master_id = None
        flash(f'Мастер для {employee.name} сброшен', 'success')
    else:
        master = Employee.query.get(master_id)
        if not master:
            flash('Выбранный мастер не найден', 'danger')
            return redirect(url_for('manage_employee_login'))
        
        employee.master_id = master_id
        flash(f'Для {employee.name} назначен мастер {master.name}', 'success')
    
    db.session.commit()
    return redirect(url_for('manage_employee_login'))
        
# ==================== УПРАВЛЕНИЕ ОПЕРАЦИЯМИ ====================

@app.route('/operations/edit/<int:operation_id>', methods=['GET', 'POST'])
def operations_edit(operation_id):
    """Редактирование операции"""
    user = check_auth('admin')
    if not user:
        return redirect(url_for('login'))
    
    operation = Operation.query.get_or_404(operation_id)
    
    if request.method == 'POST':
        # Обновляем данные операции
        operation.name = request.form.get('name')
        operation.cost = float(request.form.get('cost'))
        operation.description = request.form.get('description') or None
        
        db.session.commit()
        flash('Операция обновлена', 'success')
        return redirect(url_for('operations_list'))
    
    return render_template('operations/edit.html', operation=operation)
    
@app.route('/operations')
def operations_list():
    """Список операций"""
    user = check_auth('admin')
    if not user:
        return redirect(url_for('login'))
    
    operations = Operation.query.filter_by(is_active=True).all()
    return render_template('operations/list.html', operations=operations)

@app.route('/operations/add', methods=['GET', 'POST'])
def operations_add():
    """Добавление операции"""
    user = check_auth('admin')
    if not user:
        return redirect(url_for('login'))
    
    if request.method == 'POST':
        name = request.form.get('name')
        cost = float(request.form.get('cost'))
        description = request.form.get('description') or None
        
        operation = Operation(
            name=name,
            cost=cost,
            description=description,
            is_active=True
        )
        
        db.session.add(operation)
        db.session.commit()
        
        flash(f'Операция "{name}" добавлена', 'success')
        return redirect(url_for('operations_list'))
    
    return render_template('operations/add.html')

# ==================== РАСЧЁТ ЗАРПЛАТЫ ====================

@app.route('/salary/calculate')
@login_required()
def salary_calculate(user):
    """Страница расчёта зарплаты за период"""
    if session['role'] == 'employee':
        return redirect(url_for('dashboard'))
    
    from datetime import datetime, timedelta, date
    from models import Employee, OperationLog, Operation, Payment, BonusOperation
    from utils import calculate_balance
    from sqlalchemy import func
    
    month_names = ['Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь',
                   'Июль', 'Август', 'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь']
    
    # Определяем текущую дату
    today = datetime.now().date()
    
    # Определяем расчётный период
    if today.day < 10:
        if today.month == 1:
            year = today.year - 1
            month = 12
        else:
            year = today.year
            month = today.month - 1
        
        start_date = date(year, month, 16)
        if month == 12:
            end_date = date(year + 1, 1, 1) - timedelta(days=1)
        else:
            end_date = date(year, month + 1, 1) - timedelta(days=1)
        
        period_name = f"16-{end_date.day} {month_names[month-1]} {year}"
        payment_date = 10
        payment_month = today.month
        payment_year = today.year
        
    elif today.day < 25:
        start_date = date(today.year, today.month, 1)
        end_date = date(today.year, today.month, 15)
        period_name = f"1-15 {month_names[today.month-1]} {today.year}"
        payment_date = 25
        payment_month = today.month
        payment_year = today.year
    else:
        start_date = date(today.year, today.month, 16)
        if today.month == 12:
            end_date = date(today.year + 1, 1, 1) - timedelta(days=1)
        else:
            end_date = date(today.year, today.month + 1, 1) - timedelta(days=1)
        period_name = f"16-{end_date.day} {month_names[today.month-1]} {today.year}"
        payment_date = 10
        if today.month == 12:
            payment_month = 1
            payment_year = today.year + 1
        else:
            payment_month = today.month + 1
            payment_year = today.year
    
    # Получаем всех активных сотрудников
    employees = Employee.query.filter_by(is_active=True).all()
    
    salary_data = []
    total_salary = 0
    
    for emp in employees:
        # ========== 1. ДОЛГ НА НАЧАЛО ПЕРИОДА ==========
        # Используем calculate_balance для точного расчёта
        day_before_start = start_date - timedelta(days=1)
        balance_before = calculate_balance(emp.id, end_date=day_before_start)
        previous_debt = balance_before['balance']
        
        # ========== 2. ОПЕРАЦИИ ЗА ПЕРИОД ==========
        operations = OperationLog.query.filter(
            OperationLog.employee_id == emp.id,
            OperationLog.work_date >= start_date,
            OperationLog.work_date <= end_date,
            OperationLog.confirmed == 1
        ).all()
        
        # Получаем премии и штрафы за период
        bonuses = BonusOperation.query.filter(
            BonusOperation.employee_id == emp.id,
            BonusOperation.date >= start_date,
            BonusOperation.date <= end_date
        ).all()
        
        operations_detail = []
        period_earned = 0
        
        for op in operations:
            if op.is_hourly:
                amount = (op.hourly_hours or 0) * (emp.hourly_rate or 0)
                operations_detail.append({
                    'date': op.work_date,
                    'type': 'Почасовая',
                    'description': f"{op.hourly_hours} ч",
                    'amount': amount
                })
            else:
                operation = Operation.query.get(op.operation_id)
                if operation:
                    amount = (op.quantity or 0) * (operation.cost or 0)
                    operations_detail.append({
                        'date': op.work_date,
                        'type': 'Сдельная',
                        'description': f"{operation.name} x{op.quantity}",
                        'amount': amount
                    })
            period_earned += amount
        
        # Добавляем премии и штрафы
        for bonus in bonuses:
            if bonus.bonus_type.upper() == 'BONUS':
                operations_detail.append({
                    'date': bonus.date,
                    'type': 'Премия',
                    'description': bonus.reason or 'Премия',
                    'amount': abs(bonus.amount)
                })
                period_earned += abs(bonus.amount)
            elif bonus.bonus_type.upper() == 'PENALTY':
                operations_detail.append({
                    'date': bonus.date,
                    'type': 'Штраф',
                    'description': bonus.reason or 'Штраф',
                    'amount': -abs(bonus.amount)
                })
                period_earned -= abs(bonus.amount)
            elif bonus.bonus_type.upper() == 'ADJUSTMENT':
                operations_detail.append({
                    'date': bonus.date,
                    'type': 'Корректировка',
                    'description': bonus.reason or 'Корректировка',
                    'amount': bonus.amount
                })
                period_earned += bonus.amount
        
        # ========== 3. ВЫПЛАТЫ ЗА ПЕРИОД ==========
        period_payments = Payment.query.filter(
            Payment.employee_id == emp.id,
            Payment.date >= start_date,
            Payment.date <= end_date
        ).all()
        paid_this_period = sum(p.amount for p in period_payments)
        
        # ========== 4. ВСЕ ВЫПЛАТЫ (ДЛЯ ИНФОРМАЦИИ) ==========
        all_payments = Payment.query.filter_by(employee_id=emp.id).all()
        total_paid_all = sum(p.amount for p in all_payments)
        
        # ========== 5. ИТОГО К ВЫПЛАТЕ ==========
        # Долг + заработанное за период
        total_to_pay = previous_debt + period_earned - paid_this_period
        
        # Добавляем в результат, если есть что показывать
        if period_earned > 0 or previous_debt != 0:
            salary_data.append({
                'employee': emp,
                'operations': operations_detail,
                'previous_debt': previous_debt,
                'period_earned': period_earned,
                'paid_this_period': paid_this_period,
                'total_paid_all': total_paid_all,  # Добавлено для информации
                'to_pay': total_to_pay,
                'show_debt': previous_debt != 0
            })
            total_salary += total_to_pay
    
    return render_template('salary/calculate.html',
                         salary_data=salary_data,
                         start_date=start_date,
                         end_date=end_date,
                         period_name=period_name,
                         payment_date=payment_date,
                         payment_month=payment_month,
                         payment_year=payment_year,
                         total_salary=total_salary,
                         month_names=month_names)


@app.route('/salary/pay-period', methods=['POST'])
@login_required()
def salary_pay_period(user):
    """Выплатить зарплату всем сотрудникам за период"""
    if session['role'] == 'employee':
        return redirect(url_for('dashboard'))
    
    from datetime import datetime
    from models import Payment
    from utils import calculate_balance
    
    start_date = request.form.get('start_date')
    end_date = request.form.get('end_date')
    
    if not start_date or not end_date:
        flash('Не указан период', 'danger')
        return redirect(url_for('salary_calculate'))
    
    # Преобразуем строки в даты
    start = datetime.strptime(start_date, '%Y-%m-%d').date()
    end = datetime.strptime(end_date, '%Y-%m-%d').date()
    
    # Получаем отмеченных сотрудников
    employee_ids = request.form.getlist('employee_ids')
    payment_method = request.form.get('payment_method', 'cash')
    
    if not employee_ids:
        flash('Не выбраны сотрудники', 'warning')
        return redirect(url_for('salary_calculate'))
    
    # Используем переданного пользователя
    if not user:
        flash('Пользователь не найден', 'danger')
        return redirect(url_for('login'))
    
    # Создаём выплаты
    payments_created = 0
    payments_skipped = 0
    payments_errors = []
    
    for emp_id in employee_ids:
        # Получаем сумму к выплате из формы
        amount_key = f'amount_{emp_id}'
        amount = float(request.form.get(amount_key, 0))
        
        if amount <= 0:
            payments_skipped += 1
            continue
        
        # ПОЛУЧАЕМ ТЕКУЩИЙ БАЛАНС СОТРУДНИКА
        balance = calculate_balance(emp_id)
        current_balance = balance['balance']
        
        # Проверяем, не пытаемся ли выплатить больше, чем есть на балансе
        if amount > current_balance:
            employee = Employee.query.get(emp_id)
            payments_errors.append(f"{employee.name}: пытаемся выплатить {amount} ₽, но баланс {current_balance} ₽")
            continue
        
        # Проверяем, не было ли уже выплаты за этот период
        existing = Payment.query.filter(
            Payment.employee_id == emp_id,
            Payment.date.between(start, end)
        ).first()
        
        if existing:
            employee = Employee.query.get(emp_id)
            payments_errors.append(f"{employee.name}: выплата за этот период уже была ({existing.amount} ₽)")
            continue
        
        # Проверяем общую сумму выплат за период (не должна превышать заработанное)
        period_payments = Payment.query.filter(
            Payment.employee_id == emp_id,
            Payment.date.between(start, end)
        ).all()
        total_paid_period = sum(p.amount for p in period_payments)
        
        # Получаем ТЕКУЩИЙ БАЛАНС сотрудника (из calculate_balance)
        from utils import calculate_balance
        current_balance = calculate_balance(emp_id)['balance']

        # Проверяем, не пытаемся ли выплатить больше, чем есть на балансе
        if amount > current_balance:
            employee = Employee.query.get(emp_id)
            payments_errors.append(f"{employee.name}: пытаемся выплатить {amount} ₽, но баланс {current_balance} ₽")
            continue
        
        # Создаём выплату
        payment = Payment(
            employee_id=emp_id,
            user_id=user.id,
            amount=amount,
            date=datetime.now().date(),
            comment=f"Выплата за период {start.strftime('%d.%m.%Y')} - {end.strftime('%d.%m.%Y')}",
            payment_method=payment_method
        )
        db.session.add(payment)
        payments_created += 1
    
    db.session.commit()
    
    # Формируем сообщение
    if payments_created > 0:
        flash(f'✅ Создано выплат: {payments_created}', 'success')
    
    if payments_skipped > 0:
        flash(f'⚠️ Пропущено (нулевая сумма): {payments_skipped}', 'warning')
    
    if payments_errors:
        for error in payments_errors[:5]:  # Показываем первые 5 ошибок
            flash(f'❌ {error}', 'danger')
        if len(payments_errors) > 5:
            flash(f'... и ещё {len(payments_errors) - 5} ошибок', 'danger')
    
    return redirect(url_for('payments_list'))


@app.route('/salary/employee/<int:employee_id>/period')
@login_required()
def salary_employee_period(employee_id):
    """Детальный расчёт зарплаты сотрудника за период"""
    if session['role'] == 'employee':
        return redirect(url_for('dashboard'))
    
    from datetime import datetime, timedelta
    from models import Employee, OperationLog, Operation, Payment
    
    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')
    
    if not start_date or not end_date:
        return jsonify({'error': 'Не указан период'}), 400
    
    start = datetime.strptime(start_date, '%Y-%m-%d').date()
    end = datetime.strptime(end_date, '%Y-%m-%d').date()
    
    employee = Employee.query.get_or_404(employee_id)
    
    # Получаем операции
    operations = OperationLog.query.filter(
        OperationLog.employee_id == employee_id,
        OperationLog.work_date.between(start, end),
        OperationLog.confirmed == 1
    ).order_by(OperationLog.work_date).all()
    
    # Формируем детали
    details = []
    total = 0
    
    for op in operations:
        if op.is_hourly:
            amount = (op.hourly_hours or 0) * (employee.hourly_rate or 0)
            details.append({
                'date': op.work_date.strftime('%d.%m.%Y'),
                'type': 'Почасовая',
                'description': f"{op.hourly_hours} ч",
                'amount': amount
            })
        else:
            operation = Operation.query.get(op.operation_id)
            if operation:
                amount = (op.quantity or 0) * (operation.cost or 0)
                details.append({
                    'date': op.work_date.strftime('%d.%m.%Y'),
                    'type': 'Сдельная',
                    'description': f"{operation.name} x{op.quantity}",
                    'amount': amount
                })
            else:
                continue
        total += amount
    
    # Проверяем выплаты
    payments = Payment.query.filter(
        Payment.employee_id == employee_id,
        Payment.date.between(start, end)
    ).all()
    paid = sum(p.amount for p in payments)
    
    return jsonify({
        'employee': employee.name,
        'total': total,
        'paid': paid,
        'to_pay': total - paid,
        'details': details
    })

# ==================== ЭКСПОРТ РАСЧЁТА ЗАРПЛАТЫ В EXCEL ====================

@app.route('/export/salary/calculate')
@login_required()
def export_salary_calculate(user):
    """Экспорт расчёта зарплаты в Excel с группировкой операций и учётом долгов"""
    if session['role'] == 'employee':
        return redirect(url_for('dashboard'))
    
    from datetime import datetime, timedelta, date
    from models import Employee, OperationLog, Operation, Payment, BonusOperation
    from utils import calculate_balance
    from collections import defaultdict
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    import io
    
    # Определяем период (так же как в salary_calculate)
    today = datetime.now().date()
    month_names = ['Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь',
                   'Июль', 'Август', 'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь']
    
    if today.day < 10:
        if today.month == 1:
            year = today.year - 1
            month = 12
        else:
            year = today.year
            month = today.month - 1
        
        start_date = date(year, month, 16)
        if month == 12:
            end_date = date(year + 1, 1, 1) - timedelta(days=1)
        else:
            end_date = date(year, month + 1, 1) - timedelta(days=1)
        period_name = f"16-{end_date.day} {month_names[month-1]} {year}"
        
    elif today.day < 25:
        start_date = date(today.year, today.month, 1)
        end_date = date(today.year, today.month, 15)
        period_name = f"1-15 {month_names[today.month-1]} {today.year}"
    else:
        start_date = date(today.year, today.month, 16)
        if today.month == 12:
            end_date = date(today.year + 1, 1, 1) - timedelta(days=1)
        else:
            end_date = date(today.year, today.month + 1, 1) - timedelta(days=1)
        period_name = f"16-{end_date.day} {month_names[today.month-1]} {today.year}"
    
    # Создаём Excel файл
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Расчёт зарплаты"
    
    # Стили
    header_font = Font(bold=True, color="FFFFFF", size=12)
    header_fill = PatternFill(start_color="4472C4", end_color="4472C4", fill_type="solid")
    subheader_font = Font(bold=True, size=11)
    subheader_fill = PatternFill(start_color="D9E1F2", end_color="D9E1F2", fill_type="solid")
    center_alignment = Alignment(horizontal="center", vertical="center")
    right_alignment = Alignment(horizontal="right", vertical="center")
    money_format = '#,##0.00" ₽"'
    
    thin_border = Border(
        left=Side(style='thin'),
        right=Side(style='thin'),
        top=Side(style='thin'),
        bottom=Side(style='thin')
    )
    
    # Заголовок отчёта
    ws.merge_cells('A1:F1')
    title_cell = ws.cell(row=1, column=1)
    title_cell.value = f"Расчёт зарплаты за период: {period_name}"
    title_cell.font = Font(bold=True, size=14)
    title_cell.alignment = center_alignment
    
    ws.merge_cells('A2:F2')
    date_cell = ws.cell(row=2, column=1)
    date_cell.value = f"Дата формирования: {datetime.now().strftime('%d.%m.%Y %H:%M')}"
    date_cell.font = Font(italic=True)
    date_cell.alignment = center_alignment
    
    # Получаем всех активных сотрудников
    employees = Employee.query.filter_by(is_active=True).all()
    
    current_row = 4
    total_all = 0
    
    for emp in employees:
        # Получаем общий баланс
        balance = calculate_balance(emp.id)
        
        # Получаем операции за период
        operations = OperationLog.query.filter(
            OperationLog.employee_id == emp.id,
            OperationLog.work_date.between(start_date, end_date),
            OperationLog.confirmed == 1
        ).all()
        
        # Получаем премии/штрафы за период
        bonuses = BonusOperation.query.filter(
            BonusOperation.employee_id == emp.id,
            BonusOperation.date.between(start_date, end_date)
        ).all()
        
        # Рассчитываем заработанное за период
        earned_period = 0
        grouped_operations = defaultdict(lambda: {
            'count': 0,
            'total_quantity': 0,
            'total_hours': 0,
            'total_amount': 0,
            'operation_name': '',
            'operation_cost': 0,
            'is_hourly': False,
            'dates': []
        })
        
        # Группируем операции за период
        for op in operations:
            if op.is_hourly:
                key = f"hourly_{emp.id}"
                grouped_operations[key]['is_hourly'] = True
                grouped_operations[key]['count'] += 1
                grouped_operations[key]['total_hours'] += op.hourly_hours or 0
                amount = (op.hourly_hours or 0) * (emp.hourly_rate or 0)
                grouped_operations[key]['total_amount'] += amount
                grouped_operations[key]['dates'].append(op.work_date)
                earned_period += amount
            else:
                operation = Operation.query.get(op.operation_id)
                if operation:
                    key = f"op_{op.operation_id}"
                    grouped_operations[key]['is_hourly'] = False
                    grouped_operations[key]['count'] += 1
                    grouped_operations[key]['total_quantity'] += op.quantity or 0
                    amount = (op.quantity or 0) * (operation.cost or 0)
                    grouped_operations[key]['total_amount'] += amount
                    grouped_operations[key]['operation_name'] = operation.name
                    grouped_operations[key]['operation_cost'] = operation.cost or 0
                    grouped_operations[key]['dates'].append(op.work_date)
                    earned_period += amount
        
        # Добавляем премии/штрафы
        for bonus in bonuses:
            if bonus.bonus_type in ['BONUS', 'bonus']:
                key = f"bonus_{bonus.id}"
                grouped_operations[key]['is_hourly'] = False
                grouped_operations[key]['count'] = 1
                grouped_operations[key]['operation_name'] = f"Премия: {bonus.reason or ''}"
                grouped_operations[key]['total_amount'] = abs(bonus.amount)
                grouped_operations[key]['operation_cost'] = 0
                earned_period += abs(bonus.amount)
            elif bonus.bonus_type in ['PENALTY', 'penalty']:
                key = f"penalty_{bonus.id}"
                grouped_operations[key]['is_hourly'] = False
                grouped_operations[key]['count'] = 1
                grouped_operations[key]['operation_name'] = f"Штраф: {bonus.reason or ''}"
                grouped_operations[key]['total_amount'] = -abs(bonus.amount)
                grouped_operations[key]['operation_cost'] = 0
                earned_period -= abs(bonus.amount)
        
        # Получаем выплаты за период
        period_payments = Payment.query.filter(
            Payment.employee_id == emp.id,
            Payment.date.between(start_date, end_date)
        ).all()
        paid_period = sum(p.amount for p in period_payments)
        
        # ========== 1. ДОЛГ НА НАЧАЛО ПЕРИОДА ==========
        # Берём баланс на день ПЕРЕД началом периода
        day_before_start = start_date - timedelta(days=1)
        balance_before = calculate_balance(emp.id, end_date=day_before_start)
        previous_debt = balance_before['balance']
        if previous_debt < 0:
            previous_debt = 0
        
        # ========== 2. ИТОГО К ВЫПЛАТЕ ==========
        to_pay = previous_debt + earned_period - paid_period
        
        # Пропускаем, если нет операций и нет долга
        if not operations and not bonuses and previous_debt == 0:
            continue
        
        # Заголовок сотрудника с балансом
        ws.merge_cells(f'A{current_row}:F{current_row}')
        emp_header = ws.cell(row=current_row, column=1)
        emp_header.value = f"{emp.name} {f'({emp.position})' if emp.position else ''} - Общий баланс: {balance['balance']:,.2f} ₽"
        emp_header.font = subheader_font
        emp_header.fill = subheader_fill
        emp_header.alignment = center_alignment
        current_row += 1
        
        # Если есть долг с прошлого - показываем отдельной строкой
        if previous_debt > 0:
            ws.cell(row=current_row, column=1).value = "Долг с прошлых периодов"
            ws.cell(row=current_row, column=1).font = Font(bold=True, color="FFA500")
            ws.cell(row=current_row, column=5).value = previous_debt
            ws.cell(row=current_row, column=5).font = Font(bold=True, color="FFA500")
            ws.cell(row=current_row, column=5).number_format = money_format
            ws.cell(row=current_row, column=5).alignment = right_alignment
            current_row += 1
        
        # Заголовки таблицы
        headers = ['Тип', 'Операция', 'Количество', 'Ставка', 'Сумма', 'Примечание']
        col_widths = [15, 40, 15, 15, 20, 20]
        
        for col, header in enumerate(headers, 1):
            cell = ws.cell(row=current_row, column=col)
            cell.value = header
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = center_alignment
            cell.border = thin_border
            ws.column_dimensions[openpyxl.utils.get_column_letter(col)].width = col_widths[col-1]
        
        current_row += 1
        
        # Выводим операции за период
        for key, group in grouped_operations.items():
            col = 1
            
            # Тип
            cell = ws.cell(row=current_row, column=col)
            if 'bonus' in key:
                cell.value = 'Премия'
            elif 'penalty' in key:
                cell.value = 'Штраф'
            else:
                cell.value = 'Почасовая' if group['is_hourly'] else 'Сдельная'
            cell.alignment = center_alignment
            cell.border = thin_border
            col += 1
            
            # Операция
            if 'bonus' in key or 'penalty' in key:
                ws.cell(row=current_row, column=col).value = group['operation_name']
            elif group['is_hourly']:
                days_count = len(set(group['dates']))
                ws.cell(row=current_row, column=col).value = f'Почасовая работа ({days_count} дней)'
            else:
                times_text = f" (выполнено {group['count']} раз)"
                ws.cell(row=current_row, column=col).value = f"{group['operation_name']}{times_text}"
            ws.cell(row=current_row, column=col).border = thin_border
            col += 1
            
            # Количество
            if 'bonus' in key or 'penalty' in key:
                ws.cell(row=current_row, column=col).value = '-'
            elif group['is_hourly']:
                ws.cell(row=current_row, column=col).value = group['total_hours']
            else:
                ws.cell(row=current_row, column=col).value = group['total_quantity']
            ws.cell(row=current_row, column=col).alignment = center_alignment
            ws.cell(row=current_row, column=col).border = thin_border
            col += 1
            
            # Ставка
            if 'bonus' in key or 'penalty' in key:
                ws.cell(row=current_row, column=col).value = '-'
            elif group['is_hourly']:
                ws.cell(row=current_row, column=col).value = emp.hourly_rate
            else:
                ws.cell(row=current_row, column=col).value = group['operation_cost']
            ws.cell(row=current_row, column=col).alignment = right_alignment
            ws.cell(row=current_row, column=col).border = thin_border
            if not ('bonus' in key or 'penalty' in key):
                ws.cell(row=current_row, column=col).number_format = money_format
            col += 1
            
            # Сумма
            ws.cell(row=current_row, column=col).value = group['total_amount']
            ws.cell(row=current_row, column=col).alignment = right_alignment
            ws.cell(row=current_row, column=col).border = thin_border
            ws.cell(row=current_row, column=col).number_format = money_format
            if group['total_amount'] > 0:
                ws.cell(row=current_row, column=col).font = Font(bold=True, color="006100")
            elif group['total_amount'] < 0:
                ws.cell(row=current_row, column=col).font = Font(bold=True, color="9C0006")
            col += 1
            
            # Примечание
            if 'bonus' in key:
                ws.cell(row=current_row, column=col).value = 'Премия'
            elif 'penalty' in key:
                ws.cell(row=current_row, column=col).value = 'Штраф'
            ws.cell(row=current_row, column=col).border = thin_border
            
            current_row += 1
        
        # Итого по сотруднику
        ws.merge_cells(f'A{current_row}:D{current_row}')
        total_label = ws.cell(row=current_row, column=1)
        total_label.value = f"ИТОГО {emp.name}:"
        total_label.font = Font(bold=True)
        total_label.alignment = right_alignment
        total_label.border = thin_border
        
        # Заработано за период
        ws.cell(row=current_row, column=5).value = earned_period
        ws.cell(row=current_row, column=5).font = Font(bold=True)
        ws.cell(row=current_row, column=5).alignment = right_alignment
        ws.cell(row=current_row, column=5).border = thin_border
        ws.cell(row=current_row, column=5).number_format = money_format
        
        # Выплачено за период
        ws.cell(row=current_row, column=6).value = f"Выплачено: {paid_period:.2f} ₽"
        ws.cell(row=current_row, column=6).font = Font(italic=True)
        ws.cell(row=current_row, column=6).alignment = right_alignment
        ws.cell(row=current_row, column=6).border = thin_border
        
        current_row += 1
        
        # Строка с итогом к выплате
        if previous_debt > 0 or to_pay != earned_period:
            ws.merge_cells(f'A{current_row}:D{current_row}')
            total_pay_label = ws.cell(row=current_row, column=1)
            total_pay_label.value = f"ИТОГО К ВЫПЛАТЕ (с учётом долга {previous_debt:.2f} ₽):"
            total_pay_label.font = Font(bold=True, color="006100")
            total_pay_label.alignment = right_alignment
            total_pay_label.border = thin_border
            
            ws.cell(row=current_row, column=5).value = to_pay
            ws.cell(row=current_row, column=5).font = Font(bold=True, size=12, color="006100")
            ws.cell(row=current_row, column=5).alignment = right_alignment
            ws.cell(row=current_row, column=5).border = thin_border
            ws.cell(row=current_row, column=5).number_format = money_format
            
            current_row += 1
        
        # Пустая строка между сотрудниками
        current_row += 2
        total_all += to_pay
    
    # Общий итог
    current_row += 1
    ws.merge_cells(f'A{current_row}:D{current_row}')
    grand_total_label = ws.cell(row=current_row, column=1)
    grand_total_label.value = "ВСЕГО К ВЫПЛАТЕ (с учётом всех долгов):"
    grand_total_label.font = Font(bold=True, size=12)
    grand_total_label.alignment = right_alignment
    
    grand_total_cell = ws.cell(row=current_row, column=5)
    grand_total_cell.value = total_all
    grand_total_cell.font = Font(bold=True, size=12, color="006100")
    grand_total_cell.alignment = right_alignment
    grand_total_cell.number_format = money_format
    
    # Сохраняем в память
    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    
    # Отправляем файл
    filename = f"salary_calculation_{period_name.replace(' ', '_')}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    return send_file(
        output,
        as_attachment=True,
        download_name=filename,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )

@app.route('/payments/history')
@login_required()
def payments_history(user):
    """История выплат с группировкой по периодам"""
    if session['role'] == 'employee':
        return redirect(url_for('dashboard'))
    
    from models import Payment
    from datetime import datetime
    from collections import defaultdict
    
    # Словарь русских названий месяцев
    month_names_ru = ['Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь',
                      'Июль', 'Август', 'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь']
    
    # Получаем все выплаты, группируем по месяцам
    payments = Payment.query.order_by(Payment.date.desc()).all()
    
    # Группируем по периодам (месяц-год)
    periods = defaultdict(lambda: {
        'date': None,
        'total': 0,
        'payments': [],
        'employees': set()
    })
    
    for payment in payments:
        # Ключ периода: "Март 2026"
        month_name = month_names_ru[payment.date.month - 1]
        period_key = f"{month_name} {payment.date.year}"
        
        if not periods[period_key]['date']:
            periods[period_key]['date'] = payment.date
        
        periods[period_key]['total'] += payment.amount
        periods[period_key]['payments'].append({
            'id': payment.id,
            'employee_id': payment.employee_id,
            'employee_name': payment.employee.name if payment.employee else 'Неизвестно',
            'amount': payment.amount,
            'date': payment.date,
            'comment': payment.comment,
            'method': payment.payment_method
        })
        periods[period_key]['employees'].add(payment.employee_id)
    
    # Преобразуем в список для шаблона
    history = []
    for period_key, data in periods.items():
        history.append({
            'period': period_key,
            'date': data['date'],
            'total': data['total'],
            'payments': data['payments'],
            'employees_count': len(data['employees'])
        })
    
    # Сортируем по дате (новые сверху)
    history.sort(key=lambda x: x['date'], reverse=True)
    
    return render_template('payments/history.html', history=history)

@app.route('/payments/period/<path:period_key>')
@login_required()
def payments_period_detail(user, period_key):
    """Детальный просмотр выплат за конкретный период"""
    if session['role'] == 'employee':
        return redirect(url_for('dashboard'))
    
    from models import Payment, Employee
    from datetime import datetime, timedelta
    
    # Словарь для преобразования русских названий месяцев
    month_names = {
        'Январь': 1, 'Февраль': 2, 'Март': 3, 'Апрель': 4,
        'Май': 5, 'Июнь': 6, 'Июль': 7, 'Август': 8,
        'Сентябрь': 9, 'Октябрь': 10, 'Ноябрь': 11, 'Декабрь': 12
    }
    
    try:
        # Пробуем распарсить как "Март 2026"
        if ' ' in period_key:
            month_name, year_str = period_key.split()
            month = month_names.get(month_name)
            year = int(year_str)
        else:
            # Пробуем как "03-2026"
            month, year = map(int, period_key.split('-'))
    except Exception as e:
        print(f"Ошибка парсинга периода {period_key}: {e}")
        flash('Неверный формат периода', 'danger')
        return redirect(url_for('payments_history'))
    
    if not month or not year:
        flash('Неверный формат периода', 'danger')
        return redirect(url_for('payments_history'))
    
    # Получаем начало и конец периода
    start_date = datetime(year, month, 1).date()
    if month == 12:
        end_date = datetime(year + 1, 1, 1).date() - timedelta(days=1)
    else:
        end_date = datetime(year, month + 1, 1).date() - timedelta(days=1)
    
    # Получаем выплаты за период
    payments = Payment.query.filter(
        Payment.date.between(start_date, end_date)
    ).order_by(Payment.date.desc()).all()
    
    # Группируем по сотрудникам
    employees_dict = {}
    total = 0
    
    for payment in payments:
        emp_name = payment.employee.name if payment.employee else 'Неизвестно'
        if emp_name not in employees_dict:
            employees_dict[emp_name] = {
                'name': emp_name,
                'total': 0,
                'payments': []
            }
        
        employees_dict[emp_name]['payments'].append({
            'id': payment.id,
            'date': payment.date,
            'amount': payment.amount,
            'comment': payment.comment,
            'method': payment.payment_method
        })
        employees_dict[emp_name]['total'] += payment.amount
        total += payment.amount
    
    # Преобразуем в список для шаблона
    employees = list(employees_dict.values())
    
    return render_template('payments/period_detail.html',
                         period_key=period_key,
                         start_date=start_date,
                         end_date=end_date,
                         employees=employees,
                         total=total)

@app.route('/export/payments/period/<path:period_key>')
@login_required()
def export_payments_period(user, period_key):
    """Экспорт выплат за период в Excel"""
    if session['role'] == 'employee':
        return redirect(url_for('dashboard'))
    
    from models import Payment, Employee
    from datetime import datetime, timedelta
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    import io
    
    # Словарь для преобразования русских названий месяцев
    month_names = {
        'Январь': 1, 'Февраль': 2, 'Март': 3, 'Апрель': 4,
        'Май': 5, 'Июнь': 6, 'Июль': 7, 'Август': 8,
        'Сентябрь': 9, 'Октябрь': 10, 'Ноябрь': 11, 'Декабрь': 12
    }
    
    try:
        # Парсим период
        if ' ' in period_key:
            month_name, year_str = period_key.split()
            month = month_names.get(month_name)
            year = int(year_str)
        else:
            month, year = map(int, period_key.split('-'))
    except:
        flash('Неверный формат периода', 'danger')
        return redirect(url_for('payments_history'))
    
    # Получаем начало и конец периода
    start_date = datetime(year, month, 1).date()
    if month == 12:
        end_date = datetime(year + 1, 1, 1).date() - timedelta(days=1)
    else:
        end_date = datetime(year, month + 1, 1).date() - timedelta(days=1)
    
    # Получаем выплаты за период
    payments = Payment.query.filter(
        Payment.date.between(start_date, end_date)
    ).order_by(Payment.date.desc()).all()
    
    # Создаём Excel файл
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = f"Выплаты {period_key}"
    
    # Стили
    header_font = Font(bold=True, color="FFFFFF", size=12)
    header_fill = PatternFill(start_color="4472C4", end_color="4472C4", fill_type="solid")
    subheader_font = Font(bold=True, size=11)
    center_alignment = Alignment(horizontal="center", vertical="center")
    right_alignment = Alignment(horizontal="right", vertical="center")
    money_format = '#,##0.00" ₽"'
    
    thin_border = Border(
        left=Side(style='thin'),
        right=Side(style='thin'),
        top=Side(style='thin'),
        bottom=Side(style='thin')
    )
    
    # Заголовок отчёта
    ws.merge_cells('A1:E1')
    title_cell = ws.cell(row=1, column=1)
    title_cell.value = f"Отчёт по выплатам за {period_key}"
    title_cell.font = Font(bold=True, size=14)
    title_cell.alignment = center_alignment
    
    ws.merge_cells('A2:E2')
    date_cell = ws.cell(row=2, column=1)
    date_cell.value = f"Период: {start_date.strftime('%d.%m.%Y')} - {end_date.strftime('%d.%m.%Y')}"
    date_cell.font = Font(italic=True)
    date_cell.alignment = center_alignment
    
    ws.merge_cells('A3:E3')
    created_cell = ws.cell(row=3, column=1)
    created_cell.value = f"Дата формирования: {datetime.now().strftime('%d.%m.%Y %H:%M')}"
    created_cell.font = Font(italic=True)
    created_cell.alignment = center_alignment
    
    # Заголовки таблицы
    headers = ['Дата', 'Сотрудник', 'Сумма', 'Способ', 'Комментарий']
    col_widths = [15, 30, 15, 20, 40]
    
    for col, header in enumerate(headers, 1):
        cell = ws.cell(row=4, column=col)
        cell.value = header
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = center_alignment
        cell.border = thin_border
        ws.column_dimensions[openpyxl.utils.get_column_letter(col)].width = col_widths[col-1]
    
    # Данные
    total_sum = 0
    current_row = 5
    
    # Группируем по сотрудникам для итогов
    from collections import defaultdict
    employee_totals = defaultdict(float)
    
    for payment in payments:
        employee_name = payment.employee.name if payment.employee else 'Неизвестно'
        employee_totals[employee_name] += payment.amount
        total_sum += payment.amount
        
        # Дата
        ws.cell(row=current_row, column=1).value = payment.date.strftime('%d.%m.%Y')
        ws.cell(row=current_row, column=1).alignment = center_alignment
        ws.cell(row=current_row, column=1).border = thin_border
        
        # Сотрудник
        ws.cell(row=current_row, column=2).value = employee_name
        ws.cell(row=current_row, column=2).border = thin_border
        
        # Сумма
        ws.cell(row=current_row, column=3).value = payment.amount
        ws.cell(row=current_row, column=3).alignment = right_alignment
        ws.cell(row=current_row, column=3).border = thin_border
        ws.cell(row=current_row, column=3).number_format = money_format
        
        # Способ
        method_text = {
            'cash': 'Наличные',
            'card': 'Карта',
            'transfer': 'Перевод'
        }.get(payment.payment_method, payment.payment_method or '-')
        ws.cell(row=current_row, column=4).value = method_text
        ws.cell(row=current_row, column=4).alignment = center_alignment
        ws.cell(row=current_row, column=4).border = thin_border
        
        # Комментарий
        ws.cell(row=current_row, column=5).value = payment.comment or '-'
        ws.cell(row=current_row, column=5).border = thin_border
        
        current_row += 1
    
    # Итоговая строка
    ws.cell(row=current_row, column=1).value = "ИТОГО:"
    ws.cell(row=current_row, column=1).font = Font(bold=True)
    ws.cell(row=current_row, column=1).border = thin_border
    
    ws.merge_cells(f'B{current_row}:D{current_row}')
    ws.cell(row=current_row, column=2).value = f"Всего выплат: {len(payments)}"
    ws.cell(row=current_row, column=2).font = Font(bold=True)
    ws.cell(row=current_row, column=2).border = thin_border
    
    ws.cell(row=current_row, column=5).value = total_sum
    ws.cell(row=current_row, column=5).font = Font(bold=True, color="006100")
    ws.cell(row=current_row, column=5).alignment = right_alignment
    ws.cell(row=current_row, column=5).border = thin_border
    ws.cell(row=current_row, column=5).number_format = money_format
    
    current_row += 2
    
    # Сводка по сотрудникам
    ws.merge_cells(f'A{current_row}:E{current_row}')
    summary_title = ws.cell(row=current_row, column=1)
    summary_title.value = "Сводка по сотрудникам"
    summary_title.font = Font(bold=True, size=12)
    summary_title.alignment = center_alignment
    current_row += 1
    
    # Заголовки сводки
    summary_headers = ['Сотрудник', 'Всего выплачено']
    for col, header in enumerate(summary_headers, 1):
        cell = ws.cell(row=current_row, column=col)
        cell.value = header
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = center_alignment
        cell.border = thin_border
    
    ws.column_dimensions['A'].width = 30
    ws.column_dimensions['B'].width = 20
    
    current_row += 1
    
    for employee_name, emp_total in employee_totals.items():
        ws.cell(row=current_row, column=1).value = employee_name
        ws.cell(row=current_row, column=1).border = thin_border
        
        ws.cell(row=current_row, column=2).value = emp_total
        ws.cell(row=current_row, column=2).alignment = right_alignment
        ws.cell(row=current_row, column=2).border = thin_border
        ws.cell(row=current_row, column=2).number_format = money_format
        
        current_row += 1
    
    # Сохраняем в память
    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    
    # Отправляем файл
    filename = f"payments_{period_key.replace(' ', '_')}_{datetime.now().strftime('%Y%m%d')}.xlsx"
    return send_file(
        output,
        as_attachment=True,
        download_name=filename,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )

@app.route('/payments/charts')
@login_required()
def payments_charts(user):
    """Графики выплат"""
    if session['role'] == 'employee':
        return redirect(url_for('dashboard'))
    
    from models import Payment
    from datetime import datetime, timedelta
    from collections import defaultdict
    import json
    
    # Получаем выплаты за последние 12 месяцев
    end_date = datetime.now().date()
    start_date = end_date - timedelta(days=365)
    
    payments = Payment.query.filter(
        Payment.date.between(start_date, end_date)
    ).all()
    
    # Группируем по месяцам
    monthly_data = defaultdict(float)
    month_names_ru = ['Янв', 'Фев', 'Мар', 'Апр', 'Май', 'Июн',
                      'Июл', 'Авг', 'Сен', 'Окт', 'Ноя', 'Дек']
    
    for payment in payments:
        key = f"{payment.date.year}-{payment.date.month:02d}"
        monthly_data[key] += payment.amount
    
    # Подготавливаем данные для графика
    labels = []
    values = []
    
    for i in range(11, -1, -1):
        date = end_date - timedelta(days=30*i)
        key = f"{date.year}-{date.month:02d}"
        labels.append(f"{month_names_ru[date.month-1]} {date.year}")
        values.append(float(monthly_data.get(key, 0)))  # ← ИСПРАВЛЕНО: monthly_data, а не month_data
    
    return render_template('payments/charts.html',
                         labels=json.dumps(labels),
                         values=json.dumps(values))
                                                  
# ==================== ВНЕСЕНИЕ РАБОТЫ ====================

@app.route('/work/enter')
@login_required()
def work_enter(user):
    """Страница внесения работы"""
    # Проверяем, кто заходит
    if session['role'] == 'employee':
        return redirect(url_for('work_enter_employee'))
    
    # Для админов - все сотрудники
    if session['role'] in ['super_admin', 'admin']:
        employees = Employee.query.filter_by(is_active=True).all()
    # Для мастера - только его сотрудники
    elif session['role'] == 'master':
        # user - это объект Employee для мастера
        employees = Employee.query.filter_by(master_id=user.id, is_active=True).all()
        # Добавляем самого мастера в список? (может он тоже работает)
        # Можно добавить, если нужно
        # employees.append(user)
    else:
        employees = []
    
    operations = Operation.query.filter_by(is_active=True).all()
    now = date.today().strftime('%Y-%m-%d')
    
    return render_template('work/enter.html', 
                         employees=employees, 
                         operations=operations, 
                         now=now,
                         role=session['role'])

@app.route('/api/operation/<int:operation_id>/approve', methods=['POST'])
@login_required()
def api_approve_operation(operation_id, user):
    """Подтверждение операции мастером или админом"""
    
    operation = OperationLog.query.get_or_404(operation_id)
    employee = Employee.query.get(operation.employee_id)
    
    # Проверяем права
    if session['role'] == 'master':
        # Мастер может подтверждать только операции своих сотрудников
        if employee.master_id != user.id:
            return jsonify({'success': False, 'error': 'Нет прав'}), 403
    elif session['role'] not in ['super_admin', 'admin']:
        return jsonify({'success': False, 'error': 'Нет прав'}), 403
    
    # Обновляем статус
    operation.status = 'approved'
    operation.confirmed = 1
    operation.approved_by = user.id
    operation.approved_at = datetime.now()
    
    # Уведомляем сотрудника
    notification = Notification(
        employee_id=operation.employee_id,
        operation_id=operation.id,
        type='approved',
        message=f'Ваша операция от {operation.work_date.strftime("%d.%m.%Y")} подтверждена',
        created_at=datetime.now()
    )
    db.session.add(notification)
    
    # Помечаем уведомления мастера как прочитанные
    Notification.query.filter_by(
        operation_id=operation.id,
        type='pending'
    ).update({'is_read': True})
    
    db.session.commit()
    
    return jsonify({'success': True, 'message': 'Операция подтверждена'})

@app.route('/api/operation/<int:operation_id>/reject', methods=['POST'])
@login_required()
def api_reject_operation(operation_id, user):
    """Отклонение операции"""
    
    data = request.get_json()
    reason = data.get('reason', '')
    
    operation = OperationLog.query.get_or_404(operation_id)
    employee = Employee.query.get(operation.employee_id)
    
    # Проверяем права
    if session['role'] == 'master':
        if employee.master_id != user.id:
            return jsonify({'success': False, 'error': 'Нет прав'}), 403
    elif session['role'] not in ['super_admin', 'admin']:
        return jsonify({'success': False, 'error': 'Нет прав'}), 403
    
    # Обновляем статус
    operation.status = 'rejected'
    operation.confirmed = 0
    operation.approved_by = user.id
    operation.approved_at = datetime.now()
    operation.rejection_reason = reason
    
    # Уведомляем сотрудника
    notification = Notification(
        employee_id=operation.employee_id,
        operation_id=operation.id,
        type='rejected',
        message=f'Ваша операция от {operation.work_date.strftime("%d.%m.%Y")} отклонена: {reason}',
        created_at=datetime.now()
    )
    db.session.add(notification)
    
    # Помечаем уведомления мастера как прочитанные
    Notification.query.filter_by(
        operation_id=operation.id,
        type='pending'
    ).update({'is_read': True})
    
    db.session.commit()
    
    return jsonify({'success': True, 'message': 'Операция отклонена'})

@app.route('/api/notifications')
@login_required()
def api_get_notifications(user):
    """Получение непрочитанных уведомлений"""
    
    if session['role'] not in ['master', 'super_admin', 'admin']:
        return jsonify({'notifications': []})
    
    employee_id = user.id if session['role'] == 'master' else None
    
    # Для мастеров - их уведомления
    if employee_id:
        notifications = Notification.query.filter_by(
            employee_id=employee_id,
            is_read=False
        ).order_by(Notification.created_at.desc()).limit(20).all()
    else:
        # Для админов - все неподтверждённые операции (эскалация)
        pending_count = OperationLog.query.filter_by(
            status='pending'
        ).count()
        
        # TODO: Добавить логику эскалации (если операция висит больше X времени)
        
        return jsonify({
            'notifications': [],
            'pending_count': pending_count
        })
    
    result = []
    for n in notifications:
        operation = OperationLog.query.get(n.operation_id)
        if operation:
            employee = Employee.query.get(operation.employee_id)
            result.append({
                'id': n.id,
                'message': n.message,
                'type': n.type,
                'created_at': n.created_at.strftime('%d.%m.%Y %H:%M'),
                'operation_id': n.operation_id,
                'employee_name': employee.name if employee else 'Неизвестно'
            })
    
    return jsonify({'notifications': result})

@app.route('/api/notifications/read/<int:notification_id>', methods=['POST'])
@login_required()
def api_mark_notification_read(notification_id, user):
    """Пометить уведомление как прочитанное"""
    
    notification = Notification.query.get_or_404(notification_id)
    
    if session['role'] == 'master' and notification.employee_id != user.id:
        return jsonify({'success': False, 'error': 'Нет прав'}), 403
    
    notification.is_read = True
    db.session.commit()
    
    return jsonify({'success': True})

@app.route('/api/work/save', methods=['POST'])
def api_save_work():
    """API для сохранения работы"""
    print(f"🔍 API save work: session = {dict(session)}")
    
    if 'user_id' not in session and 'employee_id' not in session:
        return jsonify({'success': False, 'error': 'Не авторизован'}), 401
    
    try:
        data = request.form
        print(f"📦 Данные формы: {data}")
        
        employee_id = data.get('employee_id')
        operation_id = data.get('operation_id')
        quantity = float(data.get('quantity', 0))
        work_date = datetime.strptime(data.get('date'), '%Y-%m-%d').date()
        is_hourly = data.get('is_hourly') == 'true' or data.get('is_hourly') == 'True'
        
        # Определяем статус и кому отправлять уведомление
        status = 'approved'  # По умолчанию подтверждено
        notification_targets = []
        
        # Если работу вносит сотрудник за себя - нужен статус PENDING
        if 'employee_id' in session:
            if int(employee_id) == session['employee_id']:
                status = 'pending'
                
                # Находим мастера этого сотрудника
                employee = Employee.query.get(employee_id)
                if employee and employee.master_id:
                    # Уведомление мастеру
                    notification_targets.append(employee.master_id)
                else:
                    # Если нет мастера - уведомление всем админам
                    admins = User.query.filter(User.role.in_(['super_admin', 'admin'])).all()
                    for admin in admins:
                        admin_employee = Employee.query.filter_by(telegram_id=admin.telegram_id).first()
                        if admin_employee:
                            notification_targets.append(admin_employee.id)
        
        # Получаем ID создателя
        created_by = None
        if 'user_id' in session:
            user = User.query.filter_by(telegram_id=session['user_id']).first()
            created_by = user.id if user else None
        
        # Создаём запись
        log = OperationLog(
            employee_id=employee_id,
            operation_id=operation_id if not is_hourly else None,
            quantity=quantity if not is_hourly else 0,
            work_date=work_date,
            date=datetime.now(),
            confirmed=1 if status == 'approved' else 0,
            is_hourly=is_hourly,
            hourly_hours=quantity if is_hourly else None,
            status=status,
            created_by=created_by
        )
        
        db.session.add(log)
        db.session.flush()  # Чтобы получить ID операции
        
        # Создаём уведомления
        if notification_targets:
            for target_id in notification_targets:
                employee = Employee.query.get(employee_id)
                notification = Notification(
                    employee_id=target_id,
                    operation_id=log.id,
                    type='pending',
                    message=f'Новая операция от {employee.name if employee else "сотрудника"} требует подтверждения',
                    created_at=datetime.now()
                )
                db.session.add(notification)
        
        db.session.commit()
        
        # Отправляем уведомление (здесь можно добавить Telegram)
        if notification_targets:
            send_notifications(log, notification_targets)
        
        message = 'Работа сохранена'
        if status == 'pending':
            message += ' и отправлена на подтверждение мастеру'
        
        return jsonify({'success': True, 'message': message})
    
    except Exception as e:
        print(f"❌ ОШИБКА: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 400

def send_notifications(operation, target_ids):
    """Отправка уведомлений (заглушка для Telegram)"""
    # TODO: Реализовать отправку в Telegram
    print(f"🔔 Уведомление для {target_ids} об операции {operation.id}")
    pass

@app.route('/master/pending')
@login_required(role='master')
def master_pending_operations(master):
    """Страница с операциями на подтверждение"""
    
    # Находим всех подчинённых
    subordinate_ids = [emp.id for emp in Employee.query.filter_by(master_id=master.id).all()]
    
    # Получаем неподтверждённые операции
    pending_ops = OperationLog.query.filter(
        OperationLog.employee_id.in_(subordinate_ids),
        OperationLog.status == 'pending'
    ).order_by(OperationLog.work_date.desc()).all()
    
    # Обогащаем данными
    operations = []
    for op in pending_ops:
        employee = Employee.query.get(op.employee_id)
        if not employee:
            continue
        
        if op.is_hourly:
            amount = (op.hourly_hours or 0) * (employee.hourly_rate or 0)
            operations.append({
                'id': op.id,
                'date': op.work_date,
                'employee_name': employee.name,
                'type': 'Почасовая',
                'description': f'{op.hourly_hours} ч',
                'amount': amount,
                'created_at': op.date
            })
        else:
            operation = Operation.query.get(op.operation_id)
            if operation:
                amount = (op.quantity or 0) * (operation.cost or 0)
                operations.append({
                    'id': op.id,
                    'date': op.work_date,
                    'employee_name': employee.name,
                    'type': 'Сдельная',
                    'description': f'{operation.name} x{op.quantity}',
                    'amount': amount,
                    'created_at': op.date
                })
    
    # Считаем уведомления
    notifications = Notification.query.filter_by(
        employee_id=master.id,
        is_read=False
    ).count()
    
    return render_template('master/pending.html', 
                         master=master,
                         operations=operations,
                         notifications=notifications)

@app.route('/work/enter/employee')
@login_required(role='employee')
def work_enter_employee(user):
    """Страница внесения работы для сотрудника (только себя)"""
    print(f"🔍 work_enter_employee: user = {user}")
    
    from models import Operation
    from datetime import date
    
    # user уже содержит объект Employee (благодаря декоратору)
    employee = user
    
    operations = Operation.query.filter_by(is_active=True).all()
    
    return render_template('work/enter_employee.html', 
                         employee=employee,
                         operations=operations, 
                         now=date.today().strftime('%Y-%m-%d'))

# ==================== ПРЕМИИ И ШТРАФЫ ====================

@app.route('/bonus/add', methods=['GET', 'POST'])
@login_required()
def bonus_add(user):
    """Добавление премии или штрафа"""
    if session['role'] == 'employee':
        return redirect(url_for('dashboard'))
    
    from models import Employee, BonusOperation
    from datetime import datetime
    
    if request.method == 'POST':
        employee_id = request.form.get('employee_id')
        amount = float(request.form.get('amount', 0))
        bonus_type = request.form.get('bonus_type').upper()
        reason = request.form.get('reason')
        date = datetime.strptime(request.form.get('date'), '%Y-%m-%d').date()
        comment = request.form.get('comment')
        
        # Для штрафа делаем сумму отрицательной
        if bonus_type == 'PENALTY' and amount > 0:
            amount = -amount
        
        bonus = BonusOperation(
            employee_id=employee_id,
            amount=amount,
            bonus_type=bonus_type,
            reason=reason,
            date=date,
            created_at=datetime.now(),
            created_by=user.id if user else None,
            comment=comment
        )
        
        db.session.add(bonus)
        db.session.commit()
        
        type_text = "премия" if bonus_type == 'BONUS' else "штраф" if bonus_type == 'PENALTY' else "корректировка"
        flash(f'{type_text.capitalize()} на сумму {abs(amount)} ₽ добавлена', 'success')
        return redirect(url_for('bonus_list'))
    
    employees = Employee.query.filter_by(is_active=True).all()
    today = datetime.now().strftime('%Y-%m-%d')
    
    return render_template('bonus/add.html', employees=employees, today=today)


@app.route('/bonus/list')
@login_required()
def bonus_list(user):
    """Список всех премий и штрафов"""
    if session['role'] == 'employee':
        return redirect(url_for('dashboard'))
    
    from models import BonusOperation
    
    bonuses = BonusOperation.query.order_by(BonusOperation.date.desc()).all()
    
    return render_template('bonus/list.html', bonuses=bonuses)


@app.route('/bonus/delete/<int:bonus_id>', methods=['POST'])
@login_required()
def bonus_delete(user, bonus_id):
    """Удаление премии/штрафа"""
    if session['role'] == 'employee':
        return redirect(url_for('dashboard'))
    
    from models import BonusOperation
    
    bonus = BonusOperation.query.get_or_404(bonus_id)
    db.session.delete(bonus)
    db.session.commit()
    
    flash('Запись удалена', 'success')
    return redirect(url_for('bonus_list'))


@app.route('/bonus/edit/<int:bonus_id>', methods=['GET', 'POST'])
@login_required()
def bonus_edit(user, bonus_id):
    """Редактирование премии/штрафа"""
    if session['role'] == 'employee':
        return redirect(url_for('dashboard'))
    
    from models import Employee, BonusOperation
    from datetime import datetime
    
    bonus = BonusOperation.query.get_or_404(bonus_id)
    
    if request.method == 'POST':
        bonus.employee_id = request.form.get('employee_id')
        amount = float(request.form.get('amount', 0))
        bonus_type = request.form.get('bonus_type')
        bonus_type = bonus_type.upper()

        if bonus_type == 'PENALTY' and amount > 0:
            amount = -amount
            
        bonus.amount = amount
        bonus.bonus_type = bonus_type
        bonus.reason = request.form.get('reason')
        bonus.date = datetime.strptime(request.form.get('date'), '%Y-%m-%d').date()
        bonus.comment = request.form.get('comment')
        
        db.session.commit()
        
        flash('Запись обновлена', 'success')
        return redirect(url_for('bonus_list'))
    
    employees = Employee.query.filter_by(is_active=True).all()
    return render_template('bonus/edit.html', bonus=bonus, employees=employees)

# ==================== ВЫПЛАТЫ ====================

@app.route('/payments')
def payments_list():
    """Список выплат"""
    user = check_auth('admin')
    if not user:
        return redirect(url_for('login'))
    
    # Получаем выплаты с данными о сотрудниках через JOIN
    payments = db.session.query(
        Payment,
        Employee.name.label('employee_name'),
        User.username.label('user_name'),
        User.first_name.label('user_first_name')
    ).join(
        Employee, Payment.employee_id == Employee.id
    ).join(
        User, Payment.user_id == User.id
    ).order_by(
        Payment.date.desc()
    ).all()
    
    # Преобразуем в список словарей для удобства в шаблоне
    payments_list = []
    for payment, emp_name, user_name, user_first in payments:
        payments_list.append({
            'id': payment.id,
            'date': payment.date,
            'amount': payment.amount,
            'payment_method': payment.payment_method,
            'comment': payment.comment,
            'employee_name': emp_name,
            'user_display': user_name or user_first or f"ID: {payment.user_id}"
        })
    
    return render_template('payments/list.html', payments=payments_list)

@app.route('/payments/make', methods=['GET', 'POST'])
def payments_make():
    """Страница выплаты зарплаты"""
    user = check_auth('admin')
    if not user:
        return redirect(url_for('login'))
    
    if request.method == 'POST':
        employee_id = request.form.get('employee_id')
        amount = float(request.form.get('amount'))
        comment = request.form.get('comment')
        payment_method = request.form.get('payment_method')
        
        payment = Payment(
            employee_id=employee_id,
            user_id=user.id,
            amount=amount,
            date=date.today(),
            comment=comment,
            payment_method=payment_method
        )
        
        db.session.add(payment)
        db.session.commit()
        
        flash('Выплата зарегистрирована', 'success')
        return redirect(url_for('payments_list'))
    
    employees = Employee.query.filter_by(is_active=True).all()
    return render_template('payments/make.html', employees=employees)

# ==================== КАЛЕНДАРЬ ====================

@app.route('/calendar')
@login_required()
def calendar_view(user):
    """Страница календаря"""
    now = datetime.now()
    year = request.args.get('year', now.year, type=int)
    month = request.args.get('month', now.month, type=int)
    
    month_names = ['Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь',
                  'Июль', 'Август', 'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь']
    
    # Для мастера показываем календарь с его сотрудниками
    if session['role'] == 'master':
        return render_template('calendar/master.html', 
                              year=year, 
                              month=month,
                              month_names=month_names,
                              master=user)
    
    # Для админов - обычный календарь
    return render_template('calendar/view.html', 
                          year=year, 
                          month=month,
                          month_names=month_names)

@app.route('/calendar/employee')
@login_required(role='employee')
def calendar_employee(user):
    """Календарь для сотрудников (только свои операции)"""
    employee = user
    
    now = datetime.now()
    year = request.args.get('year', now.year, type=int)
    month = request.args.get('month', now.month, type=int)
    
    month_names = ['Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь',
                  'Июль', 'Август', 'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь']
    
    return render_template('calendar/employee.html', 
                          year=year, 
                          month=month,
                          month_names=month_names,
                          employee=employee)

@app.route('/api/calendar/<int:year>/<int:month>')
@login_required()
def api_calendar_data(user, year, month):
    """API для получения данных календаря"""
    try:
        # Получаем первый и последний день месяца
        first_day = date(year, month, 1)
        if month == 12:
            last_day = date(year + 1, 1, 1) - timedelta(days=1)
        else:
            last_day = date(year, month + 1, 1) - timedelta(days=1)
        
        print(f"Запрос данных за период: {first_day} - {last_day}")
        
        # Базовый запрос
        query = db.session.query(
            OperationLog.work_date,
            func.count(OperationLog.id).label('count'),
            func.sum(
                func.coalesce(OperationLog.quantity * Operation.cost, 0) +
                func.coalesce(OperationLog.hourly_hours * Employee.hourly_rate, 0)
            ).label('total')
        ).outerjoin(
            Operation, OperationLog.operation_id == Operation.id
        ).join(
            Employee, OperationLog.employee_id == Employee.id
        ).filter(
            OperationLog.work_date.between(first_day, last_day),
            OperationLog.confirmed == 1
        )
        
        # Для мастера - только его сотрудники
        if session['role'] == 'master':
            subordinate_ids = [emp.id for emp in Employee.query.filter_by(master_id=user.id).all()]
            query = query.filter(OperationLog.employee_id.in_(subordinate_ids))
        
        operations = query.group_by(OperationLog.work_date).all()
        
        print(f"Найдено операций: {len(operations)}")
        
        # Формируем словарь с данными по дням
        days_data = {}
        for work_date, count, total in operations:
            date_str = work_date.strftime('%Y-%m-%d')
            days_data[date_str] = {
                'count': count,
                'total': float(total or 0)
            }
            print(f"День {date_str}: {count} операций, сумма {total}")
        
        return jsonify({
            'success': True,
            'year': year,
            'month': month,
            'days': days_data
        })
        
    except Exception as e:
        print(f"Ошибка в api_calendar_data: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 400

@app.route('/api/calendar/day/<path:date_str>')
@login_required()
def api_calendar_day(user, date_str):
    """API для получения операций за конкретный день"""
    try:
        work_date = datetime.strptime(date_str, '%Y-%m-%d').date()
        print(f"Запрос данных за день: {work_date}")
        
        # Базовый запрос
        query = OperationLog.query.filter_by(
            work_date=work_date,
            confirmed=1
        )
        
        # Для мастера - только его сотрудники
        if session['role'] == 'master':
            subordinate_ids = [emp.id for emp in Employee.query.filter_by(master_id=user.id).all()]
            query = query.filter(OperationLog.employee_id.in_(subordinate_ids))
        
        operations = query.all()
        
        print(f"Найдено операций: {len(operations)}")
        
        # Группируем по сотрудникам
        employees = {}
        total_amount = 0
        
        for op in operations:
            employee = Employee.query.get(op.employee_id)
            if not employee:
                continue
            
            if employee.name not in employees:
                employees[employee.name] = {
                    'name': employee.name,
                    'total': 0,
                    'operations': []
                }
            
            if op.is_hourly:
                amount = (op.hourly_hours or 0) * (employee.hourly_rate or 0)
                employees[employee.name]['operations'].append({
                    'type': 'hourly',
                    'hours': op.hourly_hours,
                    'amount': amount
                })
            else:
                operation = Operation.query.get(op.operation_id)
                op_name = operation.name if operation else "Неизвестно"
                op_cost = operation.cost if operation else 0
                amount = (op.quantity or 0) * op_cost
                employees[employee.name]['operations'].append({
                    'type': 'operation',
                    'name': op_name,
                    'quantity': op.quantity,
                    'amount': amount
                })
            
            employees[employee.name]['total'] += amount
            total_amount += amount
        
        print(f"Обработано сотрудников: {len(employees)}")
        print(f"Общая сумма: {total_amount}")
        
        return jsonify({
            'success': True,
            'date': date_str,
            'employees': list(employees.values()),
            'total_amount': total_amount,
            'total_employees': len(employees)
        })
        
    except Exception as e:
        print(f"Ошибка в api_calendar_day: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 400

# ==================== ОТЧЁТЫ ====================

@app.route('/reports/')
@login_required()
def reports_index(user):  # ← ДОБАВЛЯЕМ ПАРАМЕТР user
    """Главная страница отчётов с выбором месяца"""
    if session['role'] == 'employee':
        return redirect(url_for('dashboard'))
    
    from datetime import datetime
    
    # Параметры периода (по умолчанию - текущий месяц)
    year = request.args.get('year', datetime.now().year, type=int)
    month = request.args.get('month', datetime.now().month, type=int)
    
    # Начало и конец выбранного месяца
    start_date = datetime(year, month, 1)
    if month == 12:
        end_date = datetime(year + 1, 1, 1)
    else:
        end_date = datetime(year, month + 1, 1)
    
    # Базовый запрос для операций
    work_query = OperationLog.query.filter(OperationLog.work_date >= start_date, OperationLog.work_date < end_date)
    
    # Для мастера - только его сотрудники
    if session['role'] == 'master':
        subordinate_ids = [emp.id for emp in Employee.query.filter_by(master_id=user.id).all()]
        work_query = work_query.filter(OperationLog.employee_id.in_(subordinate_ids))
    
    work_entries = work_query.all()
    
    # Базовый запрос для выплат
    payment_query = Payment.query.filter(Payment.date >= start_date, Payment.date < end_date)
    
    # Для мастера - только выплаты его сотрудникам
    if session['role'] == 'master':
        subordinate_ids = [emp.id for emp in Employee.query.filter_by(master_id=user.id).all()]
        payment_query = payment_query.filter(Payment.employee_id.in_(subordinate_ids))
    
    payments = payment_query.all()
    
    # Общая сумма начислений
    total_accruals = 0
    for entry in work_entries:
        employee = Employee.query.get(entry.employee_id)
        if entry.is_hourly:
            total_accruals += (entry.hourly_hours or 0) * (employee.hourly_rate or 0)
        else:
            operation = Operation.query.get(entry.operation_id)
            cost = operation.cost if operation else 0
            total_accruals += (entry.quantity or 0) * cost
    
    # Общая сумма выплат
    total_payments = sum(payment.amount for payment in payments)
    
    # Количество сотрудников, работавших в периоде
    active_employees = set(entry.employee_id for entry in work_entries)
    
    # Статистика по операциям
    operation_stats = {}
    for entry in work_entries:
        if not entry.is_hourly and entry.operation_id:
            operation = Operation.query.get(entry.operation_id)
            if operation:
                op_name = operation.name
                if op_name not in operation_stats:
                    operation_stats[op_name] = {
                        'count': 0,
                        'total': 0,
                        'quantity': 0
                    }
                operation_stats[op_name]['count'] += 1
                amount = (entry.quantity or 0) * (operation.cost or 0)
                operation_stats[op_name]['total'] += amount
                operation_stats[op_name]['quantity'] += (entry.quantity or 0)
    
    # Статистика по сотрудникам
    employee_stats = []
    for emp_id in active_employees:
        emp = Employee.query.get(emp_id)
        if not emp:
            continue
        emp_work = [w for w in work_entries if w.employee_id == emp_id]
        emp_payments = [p for p in payments if p.employee_id == emp_id]
        
        emp_accruals = 0
        for w in emp_work:
            if w.is_hourly:
                emp_accruals += (w.hourly_hours or 0) * (emp.hourly_rate or 0)
            else:
                operation = Operation.query.get(w.operation_id)
                cost = operation.cost if operation else 0
                emp_accruals += (w.quantity or 0) * cost
        
        employee_stats.append({
            'name': emp.name,
            'work_count': len(emp_work),
            'accruals': emp_accruals,
            'payments': sum(p.amount for p in emp_payments)
        })
    
    return render_template('reports/index.html',
                         year=year,
                         month=month,
                         total_accruals=total_accruals,
                         total_payments=total_payments,
                         balance=total_accruals - total_payments,
                         active_employees_count=len(active_employees),
                         work_entries_count=len(work_entries),
                         operation_stats=operation_stats,
                         employee_stats=employee_stats,
                         months=range(1, 13),
                         years=range(2023, datetime.now().year + 2))


@app.route('/reports/employees')
@login_required()
def reports_employees(user):
    """Отчёт по сотрудникам"""
    if session['role'] == 'employee':
        return redirect(url_for('dashboard'))
    
    from utils import calculate_balance
    
    # Если запрос от мастера - показываем только его сотрудников
    if session['role'] == 'master':
        master_id = session['employee_id']
        employees = Employee.query.filter_by(master_id=master_id, is_active=True).all()
    else:
        employees = Employee.query.filter_by(is_active=True).all()
    
    report_data = []
    total_earned = 0
    total_paid = 0
    total_balance = 0
    
    for emp in employees:
        balance = calculate_balance(emp.id)
        report_data.append({
            'employee': emp,
            'earned': balance['earned'],
            'paid': balance['paid'],
            'balance': balance['balance']
        })
        total_earned += balance['earned']
        total_paid += balance['paid']
        total_balance += balance['balance']
    
    return render_template('reports/employees.html', 
                          report_data=report_data,
                          total_earned=total_earned,
                          total_paid=total_paid,
                          total_balance=total_balance,
                          is_master=(session['role'] == 'master'))


@app.route('/reports/operations')
@login_required()
def reports_operations(user):  # ← ДОБАВИТЬ user
    """Отчёт по операциям"""
    if session['role'] == 'employee':
        return redirect(url_for('dashboard'))
    
    from sqlalchemy import func
    
    # Базовый запрос
    query = db.session.query(
        Operation.name,
        Operation.cost,
        func.count(OperationLog.id).label('count'),
        func.sum(OperationLog.quantity).label('total_quantity'),
        func.sum(OperationLog.quantity * Operation.cost).label('total_amount')
    ).outerjoin(
        OperationLog, Operation.id == OperationLog.operation_id
    ).filter(
        Operation.is_active == True,
        OperationLog.confirmed == 1
    )
    
    # Для мастера - только операции его сотрудников
    if session['role'] == 'master':
        master_id = session['employee_id']
        subordinate_ids = [emp.id for emp in Employee.query.filter_by(master_id=master_id).all()]
        query = query.filter(OperationLog.employee_id.in_(subordinate_ids))
    
    operations = query.group_by(Operation.id).all()
    
    # Почасовая работа
    hourly_query = db.session.query(
        func.sum(OperationLog.hourly_hours).label('total_hours'),
        func.sum(OperationLog.hourly_hours * Employee.hourly_rate).label('total_amount')
    ).join(
        Employee, OperationLog.employee_id == Employee.id
    ).filter(
        OperationLog.is_hourly == True,
        OperationLog.confirmed == 1
    )
    
    # Для мастера - только операции его сотрудников
    if session['role'] == 'master':
        master_id = session['employee_id']
        subordinate_ids = [emp.id for emp in Employee.query.filter_by(master_id=master_id).all()]
        hourly_query = hourly_query.filter(OperationLog.employee_id.in_(subordinate_ids))
    
    hourly = hourly_query.first()
    
    return render_template('reports/operations.html',
                          operations=operations,
                          hourly=hourly)

@app.route('/reports/period', methods=['GET', 'POST'])
@login_required()
def reports_period(user):  # ← ДОБАВИТЬ user
    """Отчёт за произвольный период"""
    if session['role'] == 'employee':
        return redirect(url_for('dashboard'))
    
    from datetime import datetime
    
    # Если GET запрос без параметров - показываем форму
    if request.method == 'GET' and not request.args.get('start_date'):
        return render_template('reports/period_form.html')
    
    # Получаем даты из запроса
    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')
    
    if not start_date or not end_date:
        flash('Укажите начало и конец периода', 'warning')
        return render_template('reports/period_form.html')
    
    try:
        start = datetime.strptime(start_date, '%Y-%m-%d').date()
        end = datetime.strptime(end_date, '%Y-%m-%d').date()
    except ValueError:
        flash('Неверный формат даты', 'danger')
        return render_template('reports/period_form.html')
    
    # Базовый запрос
    query = OperationLog.query.filter(
        OperationLog.work_date.between(start, end),
        OperationLog.confirmed == 1
    )
    
    # Для мастера - только операции его сотрудников
    if session['role'] == 'master':
        master_id = session['employee_id']
        subordinate_ids = [emp.id for emp in Employee.query.filter_by(master_id=master_id).all()]
        query = query.filter(OperationLog.employee_id.in_(subordinate_ids))
    
    operations = query.order_by(OperationLog.work_date).all()
    
    # Группируем по дням
    days = {}
    total_amount = 0
    
    for op in operations:
        employee = Employee.query.get(op.employee_id)
        if not employee:
            continue
            
        date_str = op.work_date.strftime('%Y-%m-%d')
        if date_str not in days:
            days[date_str] = {
                'date': op.work_date,
                'operations': [],
                'total': 0
            }
        
        if op.is_hourly:
            amount = (op.hourly_hours or 0) * (employee.hourly_rate or 0)
            days[date_str]['operations'].append({
                'employee': employee.name,
                'desc': f'⏰ {op.hourly_hours} ч',
                'amount': amount
            })
        else:
            operation = Operation.query.get(op.operation_id)
            op_name = operation.name if operation else "Неизвестно"
            op_cost = operation.cost if operation else 0
            amount = (op.quantity or 0) * op_cost
            days[date_str]['operations'].append({
                'employee': employee.name,
                'desc': f'⚙️ {op_name} x{op.quantity}',
                'amount': amount
            })
        
        days[date_str]['total'] += amount
        total_amount += amount
    
    return render_template('reports/period.html',
                          start_date=start,
                          end_date=end,
                          days=sorted(days.values(), key=lambda x: x['date']),
                          total_amount=total_amount)

# ==================== РЕДАКТИРОВАНИЕ ВЫПЛАТ ====================

@app.route('/payments/edit/<int:payment_id>', methods=['GET', 'POST'])
@login_required()
def payment_edit(user, payment_id):  # ← user ПЕРВЫЙ, payment_id ВТОРОЙ
    """Редактирование выплаты"""
    if session['role'] == 'employee':
        return redirect(url_for('dashboard'))
    
    payment = Payment.query.get_or_404(payment_id)
    
    if request.method == 'POST':
        payment.amount = float(request.form.get('amount'))
        payment.payment_method = request.form.get('payment_method')
        payment.comment = request.form.get('comment')
        payment.date = datetime.strptime(request.form.get('date'), '%Y-%m-%d').date()
        
        db.session.commit()
        flash('Выплата обновлена', 'success')
        return redirect(url_for('payments_list'))
    
    # GET запрос - показываем форму редактирования
    employees = Employee.query.filter_by(is_active=True).all()
    return render_template('payments/edit.html', payment=payment, employees=employees)


@app.route('/payments/delete/<int:payment_id>', methods=['POST'])
@login_required()
def payment_delete(user, payment_id):  # ← тоже исправь порядок
    """Удаление выплаты"""
    if session['role'] == 'employee':
        return redirect(url_for('dashboard'))
    
    payment = Payment.query.get_or_404(payment_id)
    db.session.delete(payment)
    db.session.commit()
    
    flash('Выплата удалена', 'success')
    return redirect(url_for('payments_list'))

# ==================== РЕДАКТИРОВАНИЕ РАБОТЫ ====================

@app.route('/work/edit/<int:operation_id>', methods=['GET', 'POST'])
@login_required()
def work_edit(user, operation_id):  # ← user ПЕРВЫЙ, operation_id ВТОРОЙ
    """Редактирование записи о работе"""
    if session['role'] == 'employee':
        return redirect(url_for('dashboard'))
    
    operation = OperationLog.query.get_or_404(operation_id)
    
    if request.method == 'POST':
        # Обновляем данные
        operation.work_date = datetime.strptime(request.form.get('date'), '%Y-%m-%d').date()
        operation.is_hourly = 'is_hourly' in request.form
        
        if operation.is_hourly:
            operation.hourly_hours = float(request.form.get('hours', 0))
            operation.quantity = 0
            operation.operation_id = None
        else:
            operation.operation_id = request.form.get('operation_id')
            operation.quantity = float(request.form.get('quantity', 0))
            operation.hourly_hours = None
        
        db.session.commit()
        flash('Запись обновлена', 'success')
        return redirect(url_for('employees_view', employee_id=operation.employee_id))
    
    # GET запрос - показываем форму редактирования
    employees = Employee.query.filter_by(is_active=True).all()
    operations_list = Operation.query.filter_by(is_active=True).all()
    
    return render_template('work/edit.html', 
                         operation=operation,
                         employees=employees,
                         operations=operations_list)


@app.route('/work/delete/<int:operation_id>', methods=['POST'])
@login_required()
def work_delete(user, operation_id):  # ← user ПЕРВЫЙ, operation_id ВТОРОЙ
    """Удаление записи о работе"""
    if session['role'] == 'employee':
        return redirect(url_for('dashboard'))
    
    operation = OperationLog.query.get_or_404(operation_id)
    employee_id = operation.employee_id
    
    db.session.delete(operation)
    db.session.commit()
    
    flash('Запись удалена', 'success')
    return redirect(url_for('employees_view', employee_id=employee_id))

# ==================== ЗАПУСК ПРИЛОЖЕНИЯ ====================

if __name__ == '__main__':
    with app.app_context():
        db.create_all()
    print(f"База данных создана: {os.path.abspath('salary_bot.db')}")
    app.run(host='0.0.0.0', port=5000)