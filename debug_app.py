import os
from app import app

print(f"Текущая директория: {os.getcwd()}")
print(f"Содержимое директории: {os.listdir('.')}")

# Попробуем получить абсолютный путь к файлу базы данных
try:
    db_path = os.path.abspath('salary_bot.db')
    print(f"Абсолютный путь к базе данных: {db_path}")
except Exception as e:
    print(f"Ошибка при получении пути: {e}")

# Проверим, существует ли файл базы данных
if os.path.exists('salary_bot.db'):
    print("Файл базы данных найден!")
    print(f"Размер файла: {os.path.getsize('salary_bot.db')} байт")
else:
    print("Файл базы данных НЕ найден!")

# Попробуем запустить приложение
print("\nПопытка инициализации базы данных...")
with app.app_context():
    from models import db
    try:
        db.create_all()
        print("База данных успешно создана/инициализирована")
    except Exception as e:
        print(f"Ошибка при создании базы данных: {e}")

print("\nПриложение готово к запуску.")