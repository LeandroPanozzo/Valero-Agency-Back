# models.py - CAMBIOS REALIZADOS

from django.db import models
from django.contrib.auth.models import User
from django.utils.text import slugify
from django.utils import timezone
from datetime import timedelta
import requests
import os
import base64
import time
from django.core.files.uploadedfile import InMemoryUploadedFile
from django.core.validators import MaxValueValidator
from django.core.exceptions import ValidationError

def validate_positive(value):
    if value <= 0:
        raise ValidationError('El valor debe ser positivo.')


# ============================================
# FUNCIONES DE IMGBB
# ============================================

IMGBB_API_KEY = 'a315981b1bce71916fb736816e14d90a'
IMGBB_UPLOAD_URL = 'https://api.imgbb.com/1/upload'

def upload_to_imgbb(image):
    try:
        if isinstance(image, InMemoryUploadedFile):
            image_data = image.read()
        elif isinstance(image, str) and os.path.isfile(image):
            with open(image, 'rb') as image_file:
                image_data = image_file.read()
        elif hasattr(image, 'path') and os.path.isfile(image.path):
            with open(image.path, 'rb') as image_file:
                image_data = image_file.read()
        else:
            image_data = image.read() if hasattr(image, 'read') else image
        
        image_base64 = base64.b64encode(image_data).decode('utf-8')
        
        data = {
            'key': IMGBB_API_KEY,
            'image': image_base64,
            'expiration': 0
        }
        
        response = requests.post(IMGBB_UPLOAD_URL, data=data)
        
        if response.status_code == 429:
            print("Error 429: Demasiadas solicitudes, esperando antes de reintentar...")
            time.sleep(60)
            return upload_to_imgbb(image)
        
        if response.status_code == 200:
            response_data = response.json()
            if response_data.get('success'):
                return response_data['data']['url']
            else:
                print(f"Error al subir imagen a ImgBB: {response_data.get('error', {}).get('message', 'Error desconocido')}")
        else:
            print(f"Error HTTP {response.status_code} al subir imagen a ImgBB")
            print(f"Respuesta: {response.text}")
        
    except Exception as e:
        print(f"Excepción al subir imagen a ImgBB: {str(e)}")
    
    return None


# ============================================
# MODELOS DE USUARIO
# ============================================

class UserProfile(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='profile', null=True, blank=True)
    nombre = models.CharField(max_length=255)
    apellido = models.CharField(max_length=255)
    foto_perfil = models.ImageField(upload_to='profile_images/', blank=True, null=True)
    descripcion_usuario = models.TextField(blank=True, null=True)
    es_trabajador = models.BooleanField(default=False)


class Trabajador(models.Model):
    DEFAULT_FOTO_PERFIL_URL = 'https://i.ibb.co/default-profile.png'
    user_profile = models.OneToOneField(UserProfile, on_delete=models.CASCADE, null=True, blank=True)
    id = models.AutoField(primary_key=True)
    correo = models.EmailField(unique=False)
    nombre = models.CharField(max_length=100)
    apellido = models.CharField(max_length=100)
    foto_perfil = models.URLField(blank=True, null=True)
    foto_perfil_local = models.ImageField(upload_to='perfil/', blank=True, null=True)
    user = models.OneToOneField(User, on_delete=models.CASCADE)

    @property
    def descripcion_usuario(self):
        if self.user_profile:
            return self.user_profile.descripcion_usuario
        return None

    @descripcion_usuario.setter
    def descripcion_usuario(self, value):
        if self.user_profile:
            self.user_profile.descripcion_usuario = value
            self.user_profile.save()

    def save(self, *args, **kwargs):
        old_instance = None
        if self.pk:
            try:
                old_instance = Trabajador.objects.get(pk=self.pk)
            except Trabajador.DoesNotExist:
                pass

        if not self.user_profile:
            self.user_profile = UserProfile.objects.create(
                nombre=self.nombre,
                apellido=self.apellido
            )

        self._handle_image('foto_perfil', 'foto_perfil_local')

        if not self.foto_perfil and not self.foto_perfil_local:
            self.foto_perfil = self.DEFAULT_FOTO_PERFIL_URL

        super().save(*args, **kwargs)

    def _handle_image(self, image_field, image_local_field):
        image_local = getattr(self, image_local_field)
        image_url = getattr(self, image_field)

        if image_local and os.path.exists(image_local.path):
            uploaded_image_url = upload_to_imgbb(image_local.path)
            if uploaded_image_url:
                setattr(self, image_field, uploaded_image_url)
            else:
                setattr(self, image_field, self.DEFAULT_FOTO_PERFIL_URL)
        elif image_url:
            setattr(self, image_field, image_url)
        else:
            setattr(self, image_field, self.DEFAULT_FOTO_PERFIL_URL)

    def get_foto_perfil(self):
        return self.foto_perfil_local.url if self.foto_perfil_local else self.foto_perfil or self.DEFAULT_FOTO_PERFIL_URL

    def __str__(self):
        return f'{self.nombre} {self.apellido}'


class Usuario(models.Model):
    correo = models.EmailField(unique=True)
    nombre_usuario = models.CharField(max_length=100)
    contraseña = models.CharField(max_length=128)
    foto_perfil = models.URLField()
    esta_subscrito = models.BooleanField(default=False)
    user = models.OneToOneField(User, on_delete=models.CASCADE)

    def __str__(self):
        return self.nombre_usuario


# ============================================
# MODELO DE NOTICIA - SIN PALABRAS CLAVE
# ============================================

class Noticia(models.Model):
    autor = models.ForeignKey(
        'Trabajador', 
        on_delete=models.CASCADE, 
        related_name='noticias', 
        null=False
    )
    editores_en_jefe = models.ManyToManyField(
        'Trabajador', 
        related_name='noticias_supervisadas',
        blank=True,
        verbose_name="Editores en jefe"
    )
    nombre_noticia = models.CharField(max_length=500)
    fecha_publicacion = models.DateField()
    url = models.URLField(max_length=200, blank=True, null=True)
    slug = models.SlugField(max_length=300, unique=True, blank=True, editable=False)
    
    # Imágenes
    imagen_local = models.ImageField(upload_to='images/', blank=True, null=True)
    imagen_1 = models.URLField(blank=True, null=True)
    imagen_1_local = models.ImageField(upload_to='images/', blank=True, null=True)
    imagen_2 = models.URLField(blank=True, null=True)
    imagen_2_local = models.ImageField(upload_to='images/', blank=True, null=True)
    imagen_3 = models.URLField(blank=True, null=True)
    imagen_3_local = models.ImageField(upload_to='images/', blank=True, null=True)
    imagen_4 = models.URLField(blank=True, null=True)
    imagen_4_local = models.ImageField(upload_to='images/', blank=True, null=True)
    imagen_5 = models.URLField(blank=True, null=True)
    imagen_5_local = models.ImageField(upload_to='images/', blank=True, null=True)
    imagen_6 = models.URLField(blank=True, null=True)
    imagen_6_local = models.ImageField(upload_to='images/', blank=True, null=True)
    
    estado = models.ForeignKey('EstadoPublicacion', on_delete=models.SET_NULL, null=True)
    solo_para_subscriptores = models.BooleanField(default=False)
    contenido = models.TextField(default='default content')
    subtitulo = models.TextField(default='default content')
    mostrar_creditos = models.BooleanField(
        default=True, 
        help_text="Si está marcado, se mostrarán los datos del autor y editores de la noticia"
    )

    class Meta:
        indexes = [
            models.Index(fields=['-fecha_publicacion', 'estado']),
            models.Index(fields=['estado', '-fecha_publicacion']),
            models.Index(fields=['slug']),
        ]
        ordering = ['-fecha_publicacion']
        verbose_name = 'Noticia'
        verbose_name_plural = 'Noticias'

    def save(self, *args, **kwargs):
        # Generar slug único
        if self.pk:
            try:
                old_instance = Noticia.objects.get(pk=self.pk)
                if old_instance.nombre_noticia != self.nombre_noticia:
                    self.slug = slugify(self.nombre_noticia)
                    original_slug = self.slug
                    count = 1
                    while Noticia.objects.filter(slug=self.slug).exclude(pk=self.pk).exists():
                        self.slug = f"{original_slug}-{count}"
                        count += 1
            except Noticia.DoesNotExist:
                pass
        else:
            self.slug = slugify(self.nombre_noticia)
            original_slug = self.slug
            count = 1
            while Noticia.objects.filter(slug=self.slug).exists():
                self.slug = f"{original_slug}-{count}"
                count += 1

        super().save(*args, **kwargs)
        
        # Procesar imágenes después de guardar
        images_updated = self._process_images()
        
        if images_updated:
            super().save(update_fields=[
                'imagen_1', 'imagen_2', 'imagen_3', 
                'imagen_4', 'imagen_5', 'imagen_6',
                'imagen_1_local', 'imagen_2_local', 'imagen_3_local',
                'imagen_4_local', 'imagen_5_local', 'imagen_6_local'
            ])
    
    def _process_images(self):
        """Procesar y subir imágenes a ImgBB"""
        from .models import upload_to_imgbb
        images_updated = False
        
        for i in range(1, 7):
            local_field_name = f'imagen_{i}_local'
            url_field_name = f'imagen_{i}'
            
            local_field = getattr(self, local_field_name)
            if local_field and hasattr(local_field, 'file'):
                imgbb_url = upload_to_imgbb(local_field)
                if imgbb_url:
                    setattr(self, url_field_name, imgbb_url)
                    setattr(self, local_field_name, None)
                    images_updated = True
                    print(f"✅ Imagen {i} subida a ImgBB: {imgbb_url}")
                else:
                    print(f"❌ Error al subir imagen {i} a ImgBB")
        
        return images_updated

    def get_contenido_preview(self, max_length=150):
        """Generar preview del contenido sin HTML"""
        if not self.contenido:
            return ''
        
        # Remover tags HTML
        text = re.sub(r'<[^>]+>', '', self.contenido)
        # Remover espacios múltiples
        text = re.sub(r'\s+', ' ', text).strip()
        
        if len(text) <= max_length:
            return text
        
        # Truncar en palabra completa
        truncated = text[:max_length]
        last_space = truncated.rfind(' ')
        if last_space > 0:
            truncated = truncated[:last_space]
        
        return truncated + '...'

    def get_absolute_url(self):
        """URL absoluta de la noticia"""
        return f'/noticias/{self.pk}-{self.slug}/'

    def get_image_urls(self):
        """Obtener todas las URLs de imágenes"""
        image_urls = []
        for i in range(1, 7):
            image_field = getattr(self, f'imagen_{i}')
            if image_field:
                image_urls.append(image_field)
        return image_urls

    def __str__(self):
        return f'{self.nombre_noticia} - {self.estado}'


class EstadoPublicacion(models.Model):
    """
    Estados fijos para las publicaciones.
    IDs fijos:
    1 = Borrador
    2 = En Papelera  
    3 = Publicado
    4 = Listo para editar
    """
    BORRADOR = 'borrador'
    EN_PAPELERA = 'en_papelera'
    PUBLICADO = 'publicado'
    LISTO_PARA_EDITAR = 'listo_para_editar'

    ESTADO_CHOICES = [
        (BORRADOR, 'Borrador'),
        (EN_PAPELERA, 'En Papelera'),
        (PUBLICADO, 'Publicado'),
        (LISTO_PARA_EDITAR, 'Listo para editar'),
    ]
    
    ID_BORRADOR = 1
    ID_EN_PAPELERA = 2
    ID_PUBLICADO = 3
    ID_LISTO_PARA_EDITAR = 4
    
    ESTADO_MAP = {
        1: BORRADOR,
        2: EN_PAPELERA,
        3: PUBLICADO,
        4: LISTO_PARA_EDITAR,
    }

    nombre_estado = models.CharField(
        max_length=20,
        choices=ESTADO_CHOICES,
        default=BORRADOR,
    )

    def __str__(self):
        return self.get_nombre_estado_display()
    
    @classmethod
    def obtener_o_crear_estado(cls, estado_id):
        if estado_id not in cls.ESTADO_MAP:
            estado_id = cls.ID_BORRADOR
        
        estado_obj, created = cls.objects.get_or_create(
            id=estado_id,
            defaults={'nombre_estado': cls.ESTADO_MAP[estado_id]}
        )
        
        if created:
            print(f"✅ Estado {estado_id} creado automáticamente: {estado_obj.nombre_estado}")
        
        return estado_obj


class Imagen(models.Model):
    nombre_imagen = models.CharField(max_length=100)
    imagen = models.URLField(null=True, blank=True)
    noticia = models.ForeignKey(Noticia, on_delete=models.CASCADE, related_name='imagenes')

    def save(self, *args, **kwargs):
        if self.imagen and not self.imagen.startswith(('http://', 'https://')):
            uploaded_url = upload_to_imgbb(self.imagen)
            if uploaded_url:
                self.imagen = uploaded_url
            else:
                print(f"Error al subir imagen a ImgBB: {self.imagen}")
        super().save(*args, **kwargs)

    def __str__(self):
        return self.nombre_imagen


class Publicidad(models.Model):
    tipo_anuncio = models.CharField(max_length=50)
    fecha_inicio = models.DateField()
    fecha_fin = models.DateField()
    url_destino = models.URLField()
    impresiones = models.IntegerField()
    clics = models.IntegerField()
    noticia = models.ForeignKey(Noticia, on_delete=models.CASCADE, related_name='publicidades')

    def __str__(self):
        return f'{self.tipo_anuncio} - {self.fecha_inicio} a {self.fecha_fin}'


# ============================================
# MODELO DE SERVICIO - SIN SUBCATEGORÍAS
# ============================================

class Servicio(models.Model):
    titulo = models.CharField(max_length=200)
    imagen = models.URLField(blank=True, null=True)
    imagen_local = models.ImageField(upload_to='servicios/', blank=True, null=True)
    descripcion = models.TextField(blank=True, null=True)
    # ELIMINADO: palabras_clave
    # ELIMINADO: subcategoria
    
    fecha_creacion = models.DateTimeField(auto_now_add=True)
    fecha_actualizacion = models.DateTimeField(auto_now=True)
    activo = models.BooleanField(default=True)
    slug = models.SlugField(max_length=250, unique=True, blank=True, editable=False)

    class Meta:
        verbose_name = 'Servicio'
        verbose_name_plural = 'Servicios'
        ordering = ['-fecha_creacion']

    def save(self, *args, **kwargs):
        if not self.slug or self.pk:
            self.slug = slugify(self.titulo)
            original_slug = self.slug
            count = 1
            while Servicio.objects.filter(slug=self.slug).exclude(pk=self.pk).exists():
                self.slug = f"{original_slug}-{count}"
                count += 1

        super().save(*args, **kwargs)

        if self.imagen_local and hasattr(self.imagen_local, 'file'):
            imgbb_url = upload_to_imgbb(self.imagen_local)
            if imgbb_url:
                self.imagen = imgbb_url
                self.imagen_local = None
                super().save(update_fields=['imagen', 'imagen_local'])

    def get_absolute_url(self):
        return f'/servicios/{self.pk}-{self.slug}/'

    def __str__(self):
        return self.titulo


# ============================================
# OTROS MODELOS
# ============================================

class PasswordResetToken(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    token = models.CharField(max_length=6, editable=False, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    used = models.BooleanField(default=False)
    
    def save(self, *args, **kwargs):
        if not self.token:
            self.token = self.generate_token()
        
        if not self.expires_at:
            self.expires_at = timezone.now() + timedelta(hours=24)
            
        super().save(*args, **kwargs)
    
    def is_valid(self):
        return not self.used and timezone.now() <= self.expires_at
    
    @staticmethod
    def generate_token():
        import random
        import string
        
        digits = string.digits
        token = ''.join(random.choice(digits) for _ in range(6))
        
        while PasswordResetToken.objects.filter(token=token).exists():
            token = ''.join(random.choice(digits) for _ in range(6))
            
        return token


class NewsletterSubscriber(models.Model):
    email = models.EmailField(unique=True)
    nombre = models.CharField(max_length=100, blank=True, null=True)
    fecha_suscripcion = models.DateTimeField(auto_now_add=True)
    activo = models.BooleanField(default=True)
    token_confirmacion = models.CharField(max_length=100, unique=True, blank=True, null=True)
    confirmado = models.BooleanField(default=False)

    class Meta:
        verbose_name = 'Suscriptor Newsletter'
        verbose_name_plural = 'Suscriptores Newsletter'
        ordering = ['-fecha_suscripcion']

    def __str__(self):
        return self.email

    def save(self, *args, **kwargs):
        if not self.token_confirmacion:
            import secrets
            self.token_confirmacion = secrets.token_urlsafe(32)
        super().save(*args, **kwargs)


class Contacto(models.Model):
    """
    Modelo para almacenar mensajes de contacto del formulario
    """
    nombre = models.CharField(max_length=200)
    email = models.EmailField()
    asunto = models.CharField(max_length=300)
    mensaje = models.TextField()
    fecha_envio = models.DateTimeField(auto_now_add=True)
    leido = models.BooleanField(default=False)
    respondido = models.BooleanField(default=False)
    
    class Meta:
        verbose_name = 'Mensaje de Contacto'
        verbose_name_plural = 'Mensajes de Contacto'
        ordering = ['-fecha_envio']
    
    def __str__(self):
        return f"{self.nombre} - {self.asunto} ({self.fecha_envio.strftime('%d/%m/%Y')})"
    
    def marcar_como_leido(self):
        """Marca el mensaje como leído"""
        self.leido = True
        self.save()
    
    def marcar_como_respondido(self):
        """Marca el mensaje como respondido"""
        self.respondido = True
        self.save()

# models.py - AGREGAR AL FINAL DEL ARCHIVO

class Testimonio(models.Model):
    """
    Modelo para almacenar testimonios de clientes
    """
    # Información del testimoniante
    nombre = models.CharField(
        max_length=200,
        help_text="Nombre completo de la persona"
    )
    cargo = models.CharField(
        max_length=200,
        help_text="Cargo o posición (ej: Directora de Operaciones)"
    )
    empresa = models.CharField(
        max_length=200,
        help_text="Nombre de la empresa"
    )
    
    # Contenido del testimonio
    texto = models.TextField(
        help_text="Texto del testimonio"
    )
    rating = models.IntegerField(
        default=5,
        validators=[
            validate_positive,
            MaxValueValidator(5)  # ← CORRECTO
        ],
        help_text="Calificación de 1 a 5 estrellas"
    )
    
    # Imagen opcional del testimoniante
    foto = models.URLField(
        blank=True,
        null=True,
        help_text="URL de la foto de perfil (opcional)"
    )
    foto_local = models.ImageField(
        upload_to='testimonios/',
        blank=True,
        null=True
    )
    
    # Metadatos
    activo = models.BooleanField(
        default=True,
        help_text="Si está activo se mostrará en el sitio web"
    )
    orden = models.IntegerField(
        default=0,
        help_text="Orden de aparición (menor número = primero)"
    )
    fecha_creacion = models.DateTimeField(auto_now_add=True)
    fecha_actualizacion = models.DateTimeField(auto_now=True)
    
    # Trabajador que lo agregó (opcional)
    creado_por = models.ForeignKey(
        'Trabajador',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='testimonios_creados'
    )

    class Meta:
        verbose_name = 'Testimonio'
        verbose_name_plural = 'Testimonios'
        ordering = ['orden', '-fecha_creacion']
        indexes = [
            models.Index(fields=['activo', 'orden']),
        ]

    def save(self, *args, **kwargs):
        """Procesar imagen si existe"""
        super().save(*args, **kwargs)
        
        # Subir imagen a ImgBB si existe
        if self.foto_local and hasattr(self.foto_local, 'file'):
            imgbb_url = upload_to_imgbb(self.foto_local)
            if imgbb_url:
                self.foto = imgbb_url
                self.foto_local = None
                super().save(update_fields=['foto', 'foto_local'])

    def __str__(self):
        return f"{self.nombre} - {self.empresa} ({'★' * self.rating})"
    
    def get_estrellas_display(self):
        """Retorna string visual de las estrellas"""
        return '★' * self.rating + '☆' * (5 - self.rating)