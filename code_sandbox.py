# code_sandbox.py
import subprocess
import tempfile
import os
import re
from typing import Tuple
import asyncio

# --- CONFIGURACIÓN DE SEGURIDAD ---

# Lista de módulos cuya importación está prohibida.
BANNED_IMPORTS = [
    'os', 'shutil', 'subprocess', 'sys', 'pathlib', 'socket',
    'requests', 'httpx', 'urllib' # Forzar el uso de las herramientas web existentes
]

# Timeout para la ejecución del código en segundos.
EXECUTION_TIMEOUT = 15

# Ruta al intérprete de Python de un entorno virtual si quieres un aislamiento total.
# Si es None, usará el intérprete de Python por defecto.
# Ejemplo: PYTHON_INTERPRETER = "/path/to/your/venv/bin/python"
PYTHON_INTERPRETER = None 

def analyze_code_for_dangers(code: str) -> bool:
    """
    Analiza el código en busca de importaciones o patrones peligrosos.
    Devuelve True si se encuentra un patrón peligroso, False en caso contrario.
    """
    for module in BANNED_IMPORTS:
        # Busca patrones como 'import os', 'from os import system'
        if re.search(r'^\s*import\s+' + re.escape(module), code, re.MULTILINE) or \
           re.search(r'^\s*from\s+' + re.escape(module), code, re.MULTILINE):
            return True
    return False

async def run_python_code_in_sandbox(code: str) -> Tuple[str, bool]:
    """
    Ejecuta un bloque de código Python en un entorno controlado y devuelve la salida.

    Args:
        code (str): El código Python a ejecutar.

    Returns:
        Tuple[str, bool]: (salida_o_error, exito)
                         - exito es True si el código se ejecutó sin errores, False en caso contrario.
    """
    if analyze_code_for_dangers(code):
        error_message = "Execution failed: Safety violation. Use of a restricted module was detected. I cannot use modules like 'os' or 'subprocess' directly. I must work within my given tools."
        return error_message, False

    # Usamos un archivo temporal para escribir el código.
    # El `delete=False` es importante para poder pasarlo como argumento al subproceso.
    with tempfile.NamedTemporaryFile(mode='w+', delete=False, suffix='.py', encoding='utf-8') as temp_file:
        temp_file.write(code)
        temp_filepath = temp_file.name

    interpreter = PYTHON_INTERPRETER or "python"

    try:
        # Ejecutar el script usando subprocess en un entorno controlado.
        process = await asyncio.create_subprocess_exec(
            interpreter, temp_filepath,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE
        )
        
        # Esperar a que el proceso termine, con un timeout.
        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=EXECUTION_TIMEOUT)

        if process.returncode == 0:
            # Éxito
            output = stdout.decode('utf-8').strip()
            return f"Execution successful. Output:\n---\n{output}\n---", True
        else:
            # Error en la ejecución
            error_output = stderr.decode('utf-8').strip()
            return f"Execution failed. Error:\n---\n{error_output}\n---", False

    except asyncio.TimeoutError:
        return f"Execution failed: The code took longer than {EXECUTION_TIMEOUT} seconds to run and was terminated.", False
    except Exception as e:
        return f"Execution failed: An unexpected sandbox error occurred: {e}", False
    finally:
        # Asegurarse de que el archivo temporal se elimine.
        if os.path.exists(temp_filepath):
            os.remove(temp_filepath)

# Bloque de prueba
async def main_test():
    print("--- Probando el Sandbox de Código ---")

    # Prueba de éxito
    safe_code = "print('Hello from the sandbox!')\nfor i in range(3):\n  print(f'Number: {i}')"
    print("\n[1] Probando código seguro:")
    output, success = await run_python_code_in_sandbox(safe_code)
    print(f"Success: {success}\nOutput:\n{output}")
    assert success

    # Prueba de error de sintaxis
    error_code = "print('This will fail'"
    print("\n[2] Probando código con error de sintaxis:")
    output, success = await run_python_code_in_sandbox(error_code)
    print(f"Success: {success}\nOutput:\n{output}")
    assert not success

    # Prueba de importación prohibida
    dangerous_code = "import os\nprint(os.getcwd())"
    print("\n[3] Probando código con importación prohibida:")
    output, success = await run_python_code_in_sandbox(dangerous_code)
    print(f"Success: {success}\nOutput:\n{output}")
    assert not success

    # Prueba de bucle infinito (timeout)
    infinite_loop = "while True:\n  pass"
    print("\n[4] Probando código con bucle infinito (timeout):")
    output, success = await run_python_code_in_sandbox(infinite_loop)
    print(f"Success: {success}\nOutput:\n{output}")
    assert not success

if __name__ == "__main__":
    asyncio.run(main_test())
