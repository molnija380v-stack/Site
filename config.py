# config.py
import os

# Секретный ключ - придумай случайный!
SECRET_KEY = 'vfbg246GFGkjh8GHJkjhg876GHgfhk'  # Поменяй на своё!

# Путь к базе данных (автоматически определится)
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATABASE_PATH = os.path.join(BASE_DIR, 'instance', 'salary_bot.db')

# Супер-админ - ОБЯЗАТЕЛЬНО ПОМЕНЯЙ ПАРОЛЬ!
SUPER_ADMIN_LOGIN = 'admin'
SUPER_ADMIN_PASSWORD = 'admin124'  # Поменяй на сложный пароль!

# Режим отладки
DEBUG = False