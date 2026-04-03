# find_db.py
import os
import glob

print("🔍 ПОИСК БАЗ ДАННЫХ")
print("="*60)

# Текущая папка
current_dir = os.getcwd()
print(f"📁 Текущая папка: {current_dir}")

# Ищем все .db файлы
db_files = glob.glob("*.db") + glob.glob("*.sqlite") + glob.glob("*.sqlite3")

if db_files:
    print(f"\n✅ Найдены базы данных:")
    for db in db_files:
        size = os.path.getsize(db)
        print(f"  • {db} - {size} байт")
        
        # Покажем дату изменения
        mod_time = os.path.getmtime(db)
        from datetime import datetime
        mod_date = datetime.fromtimestamp(mod_time).strftime('%d.%m.%Y %H:%M')
        print(f"    Последнее изменение: {mod_date}")
else:
    print(f"\n❌ Базы данных не найдены в текущей папке")

# Проверим папкой выше
parent_dir = os.path.dirname(current_dir)
print(f"\n📁 Папка выше: {parent_dir}")
db_files_parent = glob.glob(os.path.join(parent_dir, "*.db"))

if db_files_parent:
    print(f"✅ Найдены базы данных в родительской папке:")
    for db in db_files_parent:
        print(f"  • {db}")

# Проверим рабочий стол
desktop = os.path.join(os.path.expanduser("~"), "Desktop")
print(f"\n📁 Рабочий стол: {desktop}")
db_files_desktop = glob.glob(os.path.join(desktop, "*.db"))

if db_files_desktop:
    print(f"✅ Найдены базы данных на рабочем столе:")
    for db in db_files_desktop:
        print(f"  • {db}")

print("\n" + "="*60)