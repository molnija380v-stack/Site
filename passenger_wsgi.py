import sys
import os

# Добавляем путь к проекту
sys.path.insert(0, os.path.dirname(__file__))

# Импортируем приложение
from app import app as application

# Указываем, что использовать
if __name__ == '__main__':
    application.run()