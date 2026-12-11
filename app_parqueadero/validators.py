import re
from django.core.exceptions import ValidationError


class ValidadorContrasenaRobusta:
    """
    Exige que la contraseña contenga al menos:
    - 8 caracteres
    - 1 letra mayúscula (A-Z)
    - 1 letra minúscula (a-z)
    - 1 número (0-9)
    - 1 carácter especial (@, #, $, %, &, *, !, ?, _, -, etc.)
    """

    def validate(self, password, user=None):
        errores = []

        if len(password) < 8:
            errores.append('La contraseña debe tener mínimo 8 caracteres.')
        if not re.search(r'[A-Z]', password):
            errores.append('Debe incluir al menos una letra mayúscula (A-Z).')
        if not re.search(r'[a-z]', password):
            errores.append('Debe incluir al menos una letra minúscula (a-z).')
        if not re.search(r'[0-9]', password):
            errores.append('Debe incluir al menos un número (0-9).')
        if not re.search(r'[^A-Za-z0-9\s]', password):
            errores.append('Debe incluir al menos un carácter especial (ej. @, #, $, %, *, !, _).')

        if errores:
            raise ValidationError(errores)

    def get_help_text(self):
        return (
            'Tu contraseña debe tener al menos 8 caracteres e incluir una letra mayúscula, '
            'una minúscula, un número y un carácter especial.'
        )