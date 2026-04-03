# utils.py - вспомогательные функции
from datetime import datetime, timedelta, date
from models import Employee, OperationLog, Payment, Operation, User, UserRole
from sqlalchemy import func

def calculate_balance(employee_id, end_date=None):
    """Рассчитывает баланс сотрудника (зарплата + премии - штрафы - выплаты)"""
    from app import db
    from models import OperationStatus, BonusOperation, Operation, OperationLog, Payment, Employee
    from sqlalchemy import func
    
    print(f"Расчет баланса для сотрудника ID: {employee_id}, до даты: {end_date}")
    
    # Получим сотрудника для проверки ставки
    employee = Employee.query.get(employee_id)
    if employee:
        print(f"Сотрудник: {employee.name}, ставка: {employee.hourly_rate}")
    
    # БАЗОВЫЙ ЗАПРОС: все подтвержденные операции
    query = OperationLog.query.filter_by(employee_id=employee_id, confirmed=1)
    
    # Фильтр по дате, если указан
    if end_date:
        query = query.filter(OperationLog.work_date <= end_date)
    
    operations = query.all()
    
    # Считаем заработанное на операциях
    earned = 0
    for op in operations:
        if op.is_hourly:
            earned += (op.hourly_hours or 0) * (employee.hourly_rate or 0)
            print(f"  Почасовая: {op.hourly_hours} ч x {employee.hourly_rate} = {(op.hourly_hours or 0) * (employee.hourly_rate or 0)}")
        else:
            operation = Operation.query.get(op.operation_id)
            if operation:
                earned += (op.quantity or 0) * (operation.cost or 0)
                print(f"  Сдельная: {operation.name} x{op.quantity} x {operation.cost} = {(op.quantity or 0) * (operation.cost or 0)}")
    
    print(f"Заработано на операциях: {earned}")
    
    # Премии и штрафы
    bonus_query = BonusOperation.query.filter_by(employee_id=employee_id)
    if end_date:
        bonus_query = bonus_query.filter(BonusOperation.date <= end_date)
    bonuses = bonus_query.all()
    
    bonus_total = 0
    penalty_total = 0
    
    for bonus in bonuses:
        if bonus.bonus_type.upper() == 'BONUS':
            bonus_total += abs(bonus.amount)
            earned += abs(bonus.amount)
            print(f"  Премия: +{abs(bonus.amount)}")
        elif bonus.bonus_type.upper() == 'PENALTY':
            penalty_total += abs(bonus.amount)
            earned -= abs(bonus.amount)
            print(f"  Штраф: -{abs(bonus.amount)}")
        elif bonus.bonus_type.upper() == 'ADJUSTMENT':
            earned += bonus.amount
            if bonus.amount > 0:
                bonus_total += bonus.amount
                print(f"  Корректировка: +{bonus.amount}")
            else:
                penalty_total += abs(bonus.amount)
                print(f"  Корректировка: -{abs(bonus.amount)}")
    
    # ВЫПЛАТЫ
    payment_query = Payment.query.filter_by(employee_id=employee_id)
    if end_date:
        payment_query = payment_query.filter(Payment.date <= end_date)
    payments = payment_query.all()
    
    paid = 0
    for p in payments:
        paid += p.amount
        print(f"  Выплата: {p.amount} от {p.date}")
    
    # ИТОГОВЫЙ БАЛАНС
    balance = earned - paid
    
    print(f"Премии: +{bonus_total}, Штрафы: -{penalty_total}")
    print(f"Выплачено всего: {paid}")
    print(f"ИТОГОВЫЙ БАЛАНС: {balance}")
    print("-" * 50)
    
    return {
        'earned': float(earned),
        'paid': float(paid),
        'balance': float(balance),
        'operations_earned': float(earned - bonus_total + penalty_total),
        'bonus_total': float(bonus_total),
        'penalty_total': float(penalty_total)
    }
                    
def get_period_dates(period):
    """Возвращает даты начала и конца периода"""
    today = date.today()
    
    if period == 'today':
        start_date = today
        end_date = today
    elif period == 'week':
        start_date = today - timedelta(days=today.weekday())
        end_date = today
    elif period == 'month':
        start_date = today.replace(day=1)
        end_date = today
    elif period == 'year':
        start_date = today.replace(month=1, day=1)
        end_date = today
    else:  # all
        start_date = None
        end_date = None
    
    return start_date, end_date

def format_date(date_obj):
    """Форматирует дату для отображения"""
    if isinstance(date_obj, str):
        try:
            date_obj = datetime.strptime(date_obj, '%Y-%m-%d').date()
        except:
            return date_obj
    
    return date_obj.strftime('%d.%m.%Y')

def get_user_role(user_id):
    """Получает роль пользователя по Telegram ID"""
    from app import db
    user = User.query.filter_by(telegram_id=user_id).first()
    if user:
        return user.role.value if hasattr(user.role, 'value') else user.role
    return None

def get_employee_by_telegram(telegram_id):
    """Получает сотрудника по Telegram ID"""
    return Employee.query.filter_by(telegram_id=telegram_id, is_active=True).first()