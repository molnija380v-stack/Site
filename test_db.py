import os
import sqlite3

# Проверка пути
print(f"Текущая директория: {os.getcwd()}")

# Создаем тестовую базу данных
try:
    conn = sqlite3.connect('test.db')
    cursor = conn.cursor()
    cursor.execute('CREATE TABLE IF NOT EXISTS test (id INTEGER PRIMARY KEY, name TEXT)')
    cursor.execute('INSERT INTO test (name) VALUES (?)', ('test_record',))
    conn.commit()
    
    # Проверяем запись
    cursor.execute('SELECT * FROM test')
    result = cursor.fetchone()
    print(f"Запись создана: {result}")
    
    # Проверяем файл
    if os.path.exists('test.db'):
        print(f"Файл test.db создан успешно. Размер: {os.path.getsize('test.db')} байт")
    else:
        print("Файл test.db НЕ создан!")
        
    conn.close()
    
    # Удаляем тестовый файл
    if os.path.exists('test.db'):
        os.remove('test.db')
        print("Тестовый файл удален")
        
except Exception as e:
    print(f"Ошибка при работе с базой данных: {e}")