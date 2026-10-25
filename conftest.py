import sys
from pathlib import Path

# Чтобы `import smsbridge` работал из тестов без установки пакета
sys.path.insert(0, str(Path(__file__).parent))
