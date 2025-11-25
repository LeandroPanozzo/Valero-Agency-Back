# views.py - SIN SUBCATEGORÍAS NI PALABRAS CLAVE (PARTE 1/2)

from rest_framework import viewsets, permissions, status, filters
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated, IsAuthenticatedOrReadOnly
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework import generics
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework import viewsets, permissions, status, filters
from rest_framework.response import Response
from rest_framework.decorators import action
from django.db.models import Prefetch
from django.core.cache import cache
from django.utils.decorators import method_decorator
from django.views.decorators.cache import cache_page
from django.views.decorators.vary import vary_on_cookie
import html
from django.contrib.auth import get_user_model, authenticate
from django.contrib.auth.models import User
from django.shortcuts import redirect, get_object_or_404
from django.core.files.storage import default_storage
from django.core.files.base import ContentFile
from django.conf import settings
from django.utils import timezone
from django.db.models import Q, Count
from django.core.mail import send_mail

from datetime import timedelta
import os
import uuid

from .models import (
    Servicio,
    Testimonio, 
    # SubcategoriaServicio ELIMINADO
    Trabajador, 
    UserProfile, 
    Usuario, 
    Noticia, 
    EstadoPublicacion, 
    Imagen, 
    Publicidad, 
    upload_to_imgbb,
    NewsletterSubscriber,
    PasswordResetToken,
    Contacto
)

from .serializers import (
    ServicioSerializer,
    TestimonioSerializer, 
    # SubcategoriaServicioSerializer ELIMINADO
    UserProfileSerializer, 
    UserRegistrationSerializer, 
    LoginSerializer,
    TrabajadorSerializer, 
    UsuarioSerializer, 
    NoticiaSerializer,
    EstadoPublicacionSerializer, 
    ImagenSerializer, 
    PublicidadSerializer,
    UserSerializer,
    RequestPasswordResetSerializer,
    VerifyTokenSerializer,
    ResetPasswordSerializer,
    NewsletterSubscriberSerializer,
    ContactoSerializer
)

from .newsletter_utils import send_newsletter_notification, send_confirmation_email


User = get_user_model()
BASE_QUERYSET = User.objects.all()


# ============================================
# VIEWSETS BÁSICOS
# ============================================

class UserrViewSet(viewsets.ModelViewSet):
    queryset = User.objects.all()
    serializer_class = UserSerializer
    permission_classes = [permissions.AllowAny]


class TrabajadorViewSet(viewsets.ModelViewSet):
    queryset = Trabajador.objects.all()
    serializer_class = TrabajadorSerializer


class UsuarioViewSet(viewsets.ModelViewSet):
    queryset = Usuario.objects.all()
    serializer_class = UsuarioSerializer


class EstadoPublicacionViewSet(viewsets.ModelViewSet):
    queryset = EstadoPublicacion.objects.all()
    serializer_class = EstadoPublicacionSerializer


class ImagenViewSet(viewsets.ModelViewSet):
    queryset = Imagen.objects.all()
    serializer_class = ImagenSerializer


class PublicidadViewSet(viewsets.ModelViewSet):
    queryset = Publicidad.objects.all()
    serializer_class = PublicidadSerializer


# ============================================
# VIEWSET DE NOTICIAS - SIN PALABRAS CLAVE
# ============================================
from rest_framework.pagination import PageNumberPagination
class NoticiasPagination(PageNumberPagination):
    """Paginación personalizada para noticias"""
    page_size = 9  # 9 noticias por página
    page_size_query_param = 'page_size'
    max_page_size = 50
    
    def get_paginated_response(self, data):
        return Response({
            'count': self.page.paginator.count,
            'next': self.get_next_link(),
            'previous': self.get_previous_link(),
            'total_pages': self.page.paginator.num_pages,
            'current_page': self.page.number,
            'results': data
        })


class NoticiaViewSet(viewsets.ModelViewSet):
    serializer_class = NoticiaSerializer
    filter_backends = [filters.OrderingFilter, filters.SearchFilter]
    ordering_fields = ['fecha_publicacion']
    ordering = ['-fecha_publicacion']
    search_fields = ['nombre_noticia', 'subtitulo']
    pagination_class = NoticiasPagination
    lookup_field = 'pk'
    lookup_value_regex = r'[0-9]+(?:-[a-zA-Z0-9-_]+)?'
    
    def get_queryset(self):
        """Optimizar queryset con select_related y defer"""
        queryset = Noticia.objects.select_related(
            'autor', 
            'estado'
        ).prefetch_related(
            'editores_en_jefe'
        )
        
        # Si es una lista, optimizar campos
        if self.action == 'list':
            # Filtrar solo publicadas
            queryset = queryset.filter(estado_id=3)
            
            # No cargar campos pesados
            queryset = queryset.defer(
                'contenido',  # No cargar contenido completo en lista
                'imagen_2', 'imagen_3', 'imagen_4', 'imagen_5', 'imagen_6'
            ).only(
                'id', 'nombre_noticia', 'subtitulo', 'fecha_publicacion',
                'imagen_1', 'slug', 'estado', 'autor', 'mostrar_creditos',
                'solo_para_subscriptores'
            )
        
        return queryset
    
    @method_decorator(cache_page(60 * 5, key_prefix='noticias_page'))
    def list(self, request, *args, **kwargs):
        """Lista optimizada con paginación y caché"""
        context = {
            'request': request,
            'list_view': True  # Flag para usar NoticiaListSerializer
        }
        self.serializer_context = context
        return super().list(request, *args, **kwargs)
    
    def create(self, request, *args, **kwargs):
        """Crear noticia con manejo de imágenes y newsletter"""
        print("=== CREATE NOTICIA DEBUG ===")
        print("Request data:", request.data)
        print("Request files:", request.FILES)
        
        try:
            user = request.user
            if not user.is_authenticated:
                return Response(
                    {'error': 'Usuario no autenticado'}, 
                    status=status.HTTP_401_UNAUTHORIZED
                )
            
            try:
                trabajador = Trabajador.objects.get(user=user)
            except Trabajador.DoesNotExist:
                return Response(
                    {'error': 'No se encontró un trabajador asociado a este usuario'}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Procesar datos del request
            def get_value(data, key, default=None):
                """Extrae el valor de un campo que puede ser lista o valor simple"""
                value = data.get(key, default)
                if isinstance(value, list) and len(value) > 0:
                    return value[0]
                return value if value != '' else default
            
            data = {}
            
            # Campos de texto
            data['nombre_noticia'] = get_value(request.data, 'nombre_noticia', '')
            data['subtitulo'] = get_value(request.data, 'subtitulo', '')
            data['contenido'] = get_value(request.data, 'contenido', '')
            data['fecha_publicacion'] = get_value(request.data, 'fecha_publicacion')
            
            # Campos numéricos
            estado_value = get_value(request.data, 'estado', '1')
            data['estado'] = int(estado_value) if estado_value else 1
            
            autor_value = get_value(request.data, 'autor')
            data['autor'] = int(autor_value) if autor_value else trabajador.id
            
            # Campos booleanos
            solo_subs = get_value(request.data, 'solo_para_subscriptores', 'false')
            data['solo_para_subscriptores'] = solo_subs.lower() in ['true', '1', 'yes'] if isinstance(solo_subs, str) else bool(solo_subs)
            
            mostrar_cred = get_value(request.data, 'mostrar_creditos', 'true')
            data['mostrar_creditos'] = mostrar_cred.lower() in ['true', '1', 'yes'] if isinstance(mostrar_cred, str) else bool(mostrar_cred)
            
            print(f"Datos procesados: {data}")
            
            # Validar campos obligatorios
            if not data.get('nombre_noticia'):
                return Response(
                    {'error': 'El título es obligatorio'}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            if not data.get('contenido'):
                return Response(
                    {'error': 'El contenido es obligatorio'}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Validar/crear estado
            try:
                estado_obj = EstadoPublicacion.obtener_o_crear_estado(data['estado'])
                print(f"✅ Estado OK: ID={estado_obj.id}")
            except Exception as e:
                return Response(
                    {'error': f'Error al procesar estado: {str(e)}'}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Validar autor
            try:
                autor_obj = Trabajador.objects.get(pk=data['autor'])
                print(f"✅ Autor encontrado: {autor_obj.nombre} {autor_obj.apellido}")
            except Trabajador.DoesNotExist:
                return Response(
                    {'error': f'Autor con ID {data["autor"]} no existe'}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Manejar imagen si existe
            if 'imagen_1_local' in request.FILES:
                imagen_file = request.FILES['imagen_1_local']
                if isinstance(imagen_file, list):
                    imagen_file = imagen_file[0]
                
                print(f"Subiendo imagen: {imagen_file.name}")
                
                try:
                    imgbb_url = upload_to_imgbb(imagen_file)
                    if imgbb_url:
                        data['imagen_1'] = imgbb_url
                        print(f"✅ Imagen subida: {imgbb_url}")
                except Exception as img_error:
                    print(f"❌ Error al subir imagen: {str(img_error)}")
            
            # Crear el serializer
            serializer = self.get_serializer(data=data)
            
            if not serializer.is_valid():
                print("❌ ERRORES DE VALIDACIÓN:")
                print(serializer.errors)
                return Response(
                    {'error': 'Datos inválidos', 'details': serializer.errors}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Guardar la noticia
            noticia = serializer.save()
            print(f"✅ Noticia creada: ID {noticia.id}, Slug: {noticia.slug}")
            
            # Limpiar caché de forma segura
            try:
                if hasattr(cache, 'delete_pattern'):
                    cache.delete_pattern('noticias_page*')
                else:
                    cache.clear()
                print("✅ Caché limpiado")
            except Exception as cache_error:
                print(f"⚠️ No se pudo limpiar caché: {str(cache_error)}")
            
            # Si se creó en estado "Publicado", enviar newsletter
            if data['estado'] == 3:
                print("\n" + "="*50)
                print("NOTICIA CREADA EN ESTADO PUBLICADO")
                print("Enviando newsletter...")
                print("="*50)
                
                subscribers = NewsletterSubscriber.objects.filter(
                    activo=True,
                    confirmado=True
                )
                
                if subscribers.exists():
                    success_count = send_newsletter_notification(noticia, subscribers)
                    print(f"✅ Newsletter enviado: {success_count}/{subscribers.count()}")
                    
                    serializer.data['newsletter_sent'] = {
                        'total_subscribers': subscribers.count(),
                        'successful_sends': success_count
                    }
            
            return Response(serializer.data, status=status.HTTP_201_CREATED)
            
        except Exception as e:
            print(f"❌ Error inesperado: {str(e)}")
            import traceback
            traceback.print_exc()
            return Response(
                {'error': f'Error interno del servidor: {str(e)}'}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    def update(self, request, *args, **kwargs):
        """Actualizar noticia y enviar newsletter si cambia a Publicado"""
        print("\n" + "="*50)
        print("DEBUG UPDATE NOTICIA")
        print("="*50)
        
        instance = self.get_object()
        old_estado = instance.estado.id if instance.estado else None
        print(f"Estado anterior: {old_estado}")
        
        try:
            # Procesar datos igual que en create
            def get_value(data, key, default=None):
                value = data.get(key, default)
                if isinstance(value, list) and len(value) > 0:
                    return value[0]
                return value if value != '' else default
            
            data = {}
            data['nombre_noticia'] = get_value(request.data, 'nombre_noticia', instance.nombre_noticia)
            data['subtitulo'] = get_value(request.data, 'subtitulo', instance.subtitulo)
            data['contenido'] = get_value(request.data, 'contenido', instance.contenido)
            data['fecha_publicacion'] = get_value(request.data, 'fecha_publicacion', instance.fecha_publicacion)
            
            estado_value = get_value(request.data, 'estado', instance.estado.id)
            data['estado'] = int(estado_value) if estado_value else instance.estado.id
            
            autor_value = get_value(request.data, 'autor', instance.autor.id)
            data['autor'] = int(autor_value) if autor_value else instance.autor.id
            
            solo_subs = get_value(request.data, 'solo_para_subscriptores', instance.solo_para_subscriptores)
            data['solo_para_subscriptores'] = solo_subs.lower() in ['true', '1', 'yes'] if isinstance(solo_subs, str) else bool(solo_subs)
            
            mostrar_cred = get_value(request.data, 'mostrar_creditos', instance.mostrar_creditos)
            data['mostrar_creditos'] = mostrar_cred.lower() in ['true', '1', 'yes'] if isinstance(mostrar_cred, str) else bool(mostrar_cred)
            
            # Validar estado
            try:
                estado_obj = EstadoPublicacion.obtener_o_crear_estado(data['estado'])
            except Exception as e:
                return Response(
                    {'error': f'Error al procesar estado: {str(e)}'}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Validar autor
            try:
                autor_obj = Trabajador.objects.get(pk=data['autor'])
            except Trabajador.DoesNotExist:
                return Response(
                    {'error': f'Autor con ID {data["autor"]} no existe'}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Manejar imagen si existe
            if 'imagen_1_local' in request.FILES:
                imagen_file = request.FILES['imagen_1_local']
                if isinstance(imagen_file, list):
                    imagen_file = imagen_file[0]
                
                try:
                    imgbb_url = upload_to_imgbb(imagen_file)
                    if imgbb_url:
                        data['imagen_1'] = imgbb_url
                        print(f"✅ Imagen actualizada: {imgbb_url}")
                except Exception as img_error:
                    print(f"❌ Error al subir imagen: {str(img_error)}")
            elif instance.imagen_1:
                data['imagen_1'] = instance.imagen_1
            
            # Actualizar con el serializer
            serializer = self.get_serializer(instance, data=data, partial=False)
            
            if not serializer.is_valid():
                print("❌ ERRORES DE VALIDACIÓN:")
                print(serializer.errors)
                return Response(
                    {'error': 'Datos inválidos', 'details': serializer.errors}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            serializer.save()
            
            # Limpiar caché de forma segura
            try:
                if hasattr(cache, 'delete_pattern'):
                    cache.delete_pattern('noticias_page*')
                else:
                    cache.clear()
                print("✅ Caché limpiado")
            except Exception as cache_error:
                print(f"⚠️ No se pudo limpiar caché: {str(cache_error)}")
            
            # Recargar instancia
            instance.refresh_from_db()
            new_estado = instance.estado.id if instance.estado else None
            print(f"Estado nuevo: {new_estado}")
            
            # Enviar newsletter si cambió a "Publicado"
            if new_estado == 3 and old_estado != 3:
                print("\n✅ Cambió a PUBLICADO - Enviando newsletter...")
                
                subscribers = NewsletterSubscriber.objects.filter(
                    activo=True,
                    confirmado=True
                )
                
                if subscribers.exists():
                    success_count = send_newsletter_notification(instance, subscribers)
                    print(f"✅ Newsletter enviado: {success_count}/{subscribers.count()}")
                    
                    serializer.data['newsletter_sent'] = {
                        'total_subscribers': subscribers.count(),
                        'successful_sends': success_count
                    }
            
            print("="*50 + "\n")
            return Response(serializer.data)
            
        except Exception as e:
            print(f"❌ Error inesperado: {str(e)}")
            import traceback
            traceback.print_exc()
            return Response(
                {'error': f'Error interno del servidor: {str(e)}'}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    def partial_update(self, request, *args, **kwargs):
        """Actualización parcial - redirigir al update completo"""
        return self.update(request, *args, **kwargs)


# ============================================
# AUTENTICACIÓN Y REGISTRO
# ============================================

class RegisterView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = UserRegistrationSerializer(data=request.data)
        if serializer.is_valid():
            user = serializer.save()
            refresh = RefreshToken.for_user(user)
            return Response({
                'refresh': str(refresh),
                'access': str(refresh.access_token),
                'user': UserSerializer(user).data
            }, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
# views.py - CONTINUACIÓN (PARTE 2/2)
# AGREGAR ESTO AL FINAL DE LA PARTE 1

class LoginView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        print(f"Login attempt with data: {request.data}")
        
        username = request.data.get('username')
        password = request.data.get('password')
        
        if not username or not password:
            return Response({'error': 'Please provide both username and password'},
                            status=status.HTTP_400_BAD_REQUEST)
        
        user = authenticate(username=username, password=password)
        
        if user is None:
            return Response({'error': 'Invalid credentials'}, 
                            status=status.HTTP_401_UNAUTHORIZED)
        
        refresh = RefreshToken.for_user(user)
        
        try:
            from .models import Trabajador
            trabajador = Trabajador.objects.get(user=user)
            from .serializers import TrabajadorSerializer
            return Response({
                'refresh': str(refresh),
                'access': str(refresh.access_token),
                'trabajador': TrabajadorSerializer(trabajador).data
            })
        except Exception as e:
            print(f"Error fetching trabajador: {e}")
            from .serializers import UserSerializer
            return Response({
                'refresh': str(refresh),
                'access': str(refresh.access_token),
                'user': UserSerializer(user).data
            })


class CurrentUserView(APIView):
    permission_classes = [IsAuthenticated]
    
    def get(self, request):
        user = request.user
        
        try:
            trabajador = Trabajador.objects.get(user=user)
            return Response({
                'isWorker': True,
                **TrabajadorSerializer(trabajador).data
            })
        except Trabajador.DoesNotExist:
            return Response({
                'isWorker': False,
                **UserSerializer(user).data
            })


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def current_user(request):
    return Response({
        'id': request.user.id,
        'email': request.user.email,
        'username': request.user.username,
        'first_name': request.user.first_name,
        'last_name': request.user.last_name,
    })


# ============================================
# PERFIL DE USUARIO
# ============================================

class UserProfileView(generics.RetrieveUpdateAPIView):
    serializer_class = UserProfileSerializer
    permission_classes = [IsAuthenticated]

    def get_object(self):
        user = self.request.user
        if not user.is_authenticated:
            raise PermissionDenied("Usuario no autenticado.")
        
        try:
            trabajador = Trabajador.objects.get(user=user)
            try:
                profile = UserProfile.objects.get(user=user)
                profile.nombre = trabajador.nombre
                profile.apellido = trabajador.apellido
                profile.foto_perfil = trabajador.foto_perfil
                profile.descripcion_usuario = trabajador.descripcion_usuario
                profile.es_trabajador = True
                profile.save()
                return profile
            except UserProfile.DoesNotExist:
                profile = UserProfile.objects.create(
                    user=user,
                    nombre=trabajador.nombre,
                    apellido=trabajador.apellido,
                    foto_perfil=trabajador.foto_perfil,
                    descripcion_usuario=trabajador.descripcion_usuario,
                    es_trabajador=True
                )
                return profile
        except Trabajador.DoesNotExist:
            try:
                return UserProfile.objects.get(user=user)
            except UserProfile.DoesNotExist:
                profile = UserProfile.objects.create(
                    user=user,
                    nombre=user.first_name,
                    apellido=user.last_name,
                    es_trabajador=False
                )
                return profile

    def get(self, request, *args, **kwargs):
        profile = self.get_object()
        serializer = self.get_serializer(profile)
        return Response(serializer.data, status=status.HTTP_200_OK)

    def put(self, request, *args, **kwargs):
        profile = self.get_object()
        user = self.request.user
        
        try:
            trabajador = Trabajador.objects.get(user=user)
            
            nombre = request.data.get('nombre')
            apellido = request.data.get('apellido')
            descripcion_usuario = request.data.get('descripcion_usuario')
            foto_perfil_local = request.FILES.get('foto_perfil_local')
            
            if nombre:
                trabajador.nombre = nombre
            if apellido:
                trabajador.apellido = apellido
            if descripcion_usuario is not None:
                trabajador.descripcion_usuario = descripcion_usuario
            
            if foto_perfil_local:
                imgbb_url = upload_to_imgbb(foto_perfil_local)
                if imgbb_url:
                    trabajador.foto_perfil = imgbb_url
                    profile.foto_perfil = imgbb_url
                else:
                    return Response(
                        {'error': 'Error al subir la imagen a ImgBB'}, 
                        status=status.HTTP_500_INTERNAL_SERVER_ERROR
                    )
            
            trabajador.save()
            
            profile.nombre = trabajador.nombre
            profile.apellido = trabajador.apellido
            profile.foto_perfil = trabajador.foto_perfil
            profile.descripcion_usuario = trabajador.descripcion_usuario
            profile.save()
            
        except Trabajador.DoesNotExist:
            serializer = self.get_serializer(profile, data=request.data, partial=True)
            if serializer.is_valid():
                serializer.save()
            else:
                return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        
        serializer = self.get_serializer(profile)
        return Response(serializer.data, status=status.HTTP_200_OK)


# ============================================
# RECUPERACIÓN DE CONTRASEÑA
# ============================================

class RequestPasswordResetView(APIView):
    def post(self, request):
        serializer = RequestPasswordResetSerializer(data=request.data)
        if serializer.is_valid():
            email = serializer.validated_data['email']
            user = User.objects.get(email=email)
            
            token_obj = PasswordResetToken.objects.create(user=user)
            
            subject = "Recuperación de contraseña"
            message = f"""
            Hola {user.username},
            
            Recibimos una solicitud para restablecer tu contraseña.
            
            Tu código de recuperación es: {token_obj.token}
            
            Este código es válido por 24 horas.
            
            Si no solicitaste este cambio, puedes ignorar este correo.
            
            Saludos,
            El equipo de [Nombre de tu aplicación]
            """
            
            send_mail(
                subject,
                message,
                settings.DEFAULT_FROM_EMAIL,
                [email],
                fail_silently=False,
            )
            
            return Response({"message": "Se ha enviado un correo con instrucciones para recuperar tu contraseña."}, status=status.HTTP_200_OK)
        
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class VerifyTokenView(APIView):
    def post(self, request):
        serializer = VerifyTokenSerializer(data=request.data)
        if serializer.is_valid():
            return Response({"message": "Token válido."}, status=status.HTTP_200_OK)
        
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class ResetPasswordView(APIView):
    def post(self, request):
        serializer = ResetPasswordSerializer(data=request.data)
        if serializer.is_valid():
            token = serializer.validated_data['token']
            password = serializer.validated_data['password']
            
            token_obj = PasswordResetToken.objects.get(token=token)
            
            user = token_obj.user
            user.set_password(password)
            user.save()
            
            token_obj.used = True
            token_obj.save()
            
            return Response({"message": "Contraseña actualizada exitosamente."}, status=status.HTTP_200_OK)
        
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


# ============================================
# ADMIN Y LISTAS
# ============================================

class AdminViewSet(viewsets.ModelViewSet):
    queryset = BASE_QUERYSET.filter(is_staff=True)
    serializer_class = UserRegistrationSerializer
    permission_classes = [permissions.IsAdminUser]

    @action(detail=False, methods=['get'])
    def dashboard(self, request):
        total_users = User.objects.count()
        total_noticias = Noticia.objects.count()
        return Response({
            'total_users': total_users,
            'total_noticias': total_noticias,
        })


class EstadoPublicacionList(generics.ListAPIView):
    queryset = EstadoPublicacion.objects.all()
    serializer_class = EstadoPublicacionSerializer


class TrabajadorList(generics.ListAPIView):
    queryset = Trabajador.objects.all()
    serializer_class = TrabajadorSerializer


class UserProfileViewSet(viewsets.ModelViewSet):
    queryset = UserProfile.objects.all()
    serializer_class = UserProfileSerializer

    def perform_update(self, serializer):
        serializer.save()


# ============================================
# UPLOAD DE IMÁGENES
# ============================================

@api_view(['POST'])
def upload_image(request):
    if 'image' not in request.FILES:
        return Response({'error': 'No image file found'}, status=status.HTTP_400_BAD_REQUEST)

    image = request.FILES['image']

    if not image.name.lower().endswith(('.png', '.jpg', '.jpeg', '.gif', '.webp')):
        return Response({
            'error': 'Tipo de archivo no soportado. Por favor suba una imagen PNG, JPG, JPEG, GIF o WebP.'
        }, status=status.HTTP_400_BAD_REQUEST)

    if image.size > 32 * 1024 * 1024:
        return Response({
            'error': 'El archivo es demasiado grande. El tamaño máximo es 32MB.'
        }, status=status.HTTP_400_BAD_REQUEST)

    uploaded_url = upload_to_imgbb(image)

    if uploaded_url:
        return Response({
            'success': True, 
            'url': uploaded_url,
            'message': 'Imagen subida exitosamente a ImgBB'
        })
    else:
        return Response({
            'error': 'Error al subir la imagen a ImgBB. Verifique que la imagen sea válida.'
        }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


# ============================================
# REDIRECCIÓN
# ============================================

def redirect_to_home(request):
    return redirect('/home/')


# ============================================
# SERVICIOS VIEWSET - SIN SUBCATEGORÍAS
# ============================================

class ServicioViewSet(viewsets.ModelViewSet):
    """
    ViewSet para gestionar servicios
    """
    queryset = Servicio.objects.all()
    serializer_class = ServicioSerializer
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['titulo', 'descripcion']  # ELIMINADO: 'palabras_clave'
    ordering_fields = ['fecha_creacion', 'titulo']
    ordering = ['-fecha_creacion']
    lookup_field = 'pk'
    permission_classes = [IsAuthenticatedOrReadOnly]
    
    def list(self, request, *args, **kwargs):
        """Override list para controlar qué servicios se muestran"""
        print("=== DEBUG PROFUNDO LISTA SERVICIOS ===")
        
        # Obtener todos los servicios sin filtrar
        todos_servicios = Servicio.objects.all()
        print(f"Total servicios en BD: {todos_servicios.count()}")
        
        # Verificar cada servicio directamente desde la BD
        for servicio in todos_servicios:
            print(f"📊 Desde BD - ID: {servicio.id}, Título: {servicio.titulo}, Activo: {servicio.activo}")
        
        # Serializar los datos
        serializer = self.get_serializer(todos_servicios, many=True)
        
        # Verificar qué se está enviando en la serialización
        print("📤 Datos serializados enviados al frontend:")
        for i, data in enumerate(serializer.data):
            print(f"   - ID: {data['id']}, Activo: {data.get('activo', 'NO EXISTE')}")
        
        return Response(serializer.data)
    
    @action(detail=False, methods=['get'], url_path='activos')
    def activos(self, request):
        """Obtener todos los servicios activos"""
        servicios = Servicio.objects.filter(activo=True)
        
        limit = request.query_params.get('limit')
        if limit:
            try:
                servicios = servicios[:int(limit)]
            except ValueError:
                pass
        
        serializer = self.get_serializer(servicios, many=True)
        return Response(serializer.data)
    
    @action(detail=True, methods=['post'], url_path='toggle-activo')
    def toggle_activo(self, request, pk=None):
        try:
            servicio = self.get_object()
            
            # Descubrir el nombre real de la tabla
            print(f"Nombre de la tabla: {servicio._meta.db_table}")
            
            # Resto del código...
            servicio.activo = not servicio.activo
            servicio.save()
            servicio.refresh_from_db()
            
            return Response({
                'activo': servicio.activo,
                'message': f'Servicio {"activado" if servicio.activo else "desactivado"} exitosamente'
            })
        except Exception as e:
            print(f"Error: {str(e)}")
            return Response(
                {'error': 'Error interno del servidor'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    def create(self, request, *args, **kwargs):
        """Override create para manejar correctamente"""
        print("=== CREATE SERVICIO DEBUG ===")
        print("Request data:", request.data)
        
        try:
            def get_value(data, key, default=None):
                value = data.get(key, default)
                if isinstance(value, list) and len(value) > 0:
                    return value[0]
                return value if value != '' else default
            
            data = {}
            data['titulo'] = get_value(request.data, 'titulo', '')
            data['descripcion'] = get_value(request.data, 'descripcion', '')
            # ELIMINADO: data['palabras_clave']
            
            activo_value = get_value(request.data, 'activo', 'true')
            data['activo'] = activo_value.lower() in ['true', '1', 'yes'] if isinstance(activo_value, str) else bool(activo_value)
            
            print(f"Datos procesados: {data}")
            
            if not data.get('titulo'):
                return Response(
                    {'error': 'El título es obligatorio'}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            if 'imagen_local' in request.FILES:
                imagen_file = request.FILES['imagen_local']
                if isinstance(imagen_file, list) and len(imagen_file) > 0:
                    imagen_file = imagen_file[0]
                
                try:
                    imgbb_url = upload_to_imgbb(imagen_file)
                    if imgbb_url:
                        data['imagen'] = imgbb_url
                        print(f"Imagen subida: {imgbb_url}")
                except Exception as img_error:
                    print(f"Error al subir imagen: {str(img_error)}")
            
            serializer = self.get_serializer(data=data)
            
            if not serializer.is_valid():
                print("❌ Errores:", serializer.errors)
                return Response(
                    {'error': 'Datos inválidos', 'details': serializer.errors}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            servicio = serializer.save()
            print(f"✅ Servicio creado: ID {servicio.id}")
            
            return Response(serializer.data, status=status.HTTP_201_CREATED)
            
        except Exception as e:
            print(f"Error: {str(e)}")
            import traceback
            traceback.print_exc()
            return Response(
                {'error': f'Error interno: {str(e)}'}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )


# ============================================
# NEWSLETTER Y CONTACTO VIEWSETS
# ============================================

# Agregar/actualizar en views.py

class NewsletterSubscriberViewSet(viewsets.ModelViewSet):
    queryset = NewsletterSubscriber.objects.all()
    serializer_class = NewsletterSubscriberSerializer
    permission_classes = [AllowAny]
    
    def create(self, request, *args, **kwargs):
        """Suscribirse al newsletter"""
        email = request.data.get('email')
        nombre = request.data.get('nombre', '')
        
        if not email:
            return Response(
                {'error': 'El email es requerido'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        subscriber, created = NewsletterSubscriber.objects.get_or_create(
            email=email,
            defaults={'nombre': nombre}
        )
        
        if not created:
            if subscriber.confirmado:
                return Response(
                    {'message': 'Este email ya está suscrito'},
                    status=status.HTTP_200_OK
                )
            else:
                send_confirmation_email(subscriber)
                return Response(
                    {'message': 'Te hemos reenviado el email de confirmación'},
                    status=status.HTTP_200_OK
                )
        
        if send_confirmation_email(subscriber):
            return Response(
                {'message': 'Suscripción exitosa. Por favor revisa tu email para confirmar.'},
                status=status.HTTP_201_CREATED
            )
        else:
            subscriber.delete()
            return Response(
                {'error': 'Error al enviar el email de confirmación'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False, methods=['get'], url_path='confirmar/(?P<token>[^/.]+)')
    def confirmar(self, request, token=None):
        """Confirmar suscripción - CAMBIADO A GET"""
        print(f"🔍 Token recibido: {token}")
        
        try:
            subscriber = NewsletterSubscriber.objects.get(token_confirmacion=token)
            
            if subscriber.confirmado:
                return Response(
                    {'message': 'Esta suscripción ya ha sido confirmada anteriormente'},
                    status=status.HTTP_200_OK
                )
            
            subscriber.confirmado = True
            subscriber.activo = True
            subscriber.save()
            
            print(f"✅ Suscripción confirmada para: {subscriber.email}")
            
            return Response(
                {'message': 'Suscripción confirmada exitosamente'},
                status=status.HTTP_200_OK
            )
        except NewsletterSubscriber.DoesNotExist:
            print(f"❌ Token no encontrado: {token}")
            return Response(
                {'error': 'Token inválido o expirado'},
                status=status.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            print(f"❌ Error: {str(e)}")
            return Response(
                {'error': f'Error al confirmar suscripción: {str(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False, methods=['post'])
    def cancelar(self, request):
        """Cancelar suscripción"""
        email = request.data.get('email')
        
        if not email:
            return Response(
                {'error': 'El email es requerido'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        try:
            subscriber = NewsletterSubscriber.objects.get(email=email)
            subscriber.activo = False
            subscriber.save()
            
            return Response(
                {'message': 'Suscripción cancelada exitosamente'},
                status=status.HTTP_200_OK
            )
        except NewsletterSubscriber.DoesNotExist:
            return Response(
                {'error': 'Email no encontrado'},
                status=status.HTTP_404_NOT_FOUND
            )

class TestimonioViewSet(viewsets.ModelViewSet):
    """
    ViewSet para gestionar testimonios
    """
    queryset = Testimonio.objects.all()
    serializer_class = TestimonioSerializer
    filter_backends = [filters.OrderingFilter, filters.SearchFilter]
    ordering_fields = ['orden', 'fecha_creacion', 'rating']
    ordering = ['orden', '-fecha_creacion']
    search_fields = ['nombre', 'empresa', 'cargo']
    
    def get_permissions(self):
        """
        Permisos:
        - Lista y detalle: público (AllowAny)
        - Crear, editar, eliminar: solo staff
        """
        if self.action in ['list', 'retrieve', 'activos']:
            return [AllowAny()]
        return [IsAuthenticated(), permissions.IsAdminUser()]
    
    def get_queryset(self):
        """
        Filtrar testimonios según la acción
        """
        queryset = Testimonio.objects.all()
        
        # Si no es staff, solo mostrar activos
        if not self.request.user.is_staff:
            queryset = queryset.filter(activo=True)
        
        return queryset
    
    @action(detail=False, methods=['get'], url_path='activos')
    def activos(self, request):
        """Obtener solo testimonios activos (para el frontend público)"""
        testimonios = Testimonio.objects.filter(activo=True).order_by('orden', '-fecha_creacion')
        
        # Opción de limitar cantidad
        limit = request.query_params.get('limit')
        if limit:
            try:
                testimonios = testimonios[:int(limit)]
            except ValueError:
                pass
        
        serializer = self.get_serializer(testimonios, many=True)
        return Response(serializer.data)
    
    @action(detail=True, methods=['post'], url_path='toggle-activo')
    def toggle_activo(self, request, pk=None):
        """Activar/desactivar testimonio"""
        try:
            testimonio = self.get_object()
            testimonio.activo = not testimonio.activo
            testimonio.save()
            
            return Response({
                'activo': testimonio.activo,
                'message': f'Testimonio {"activado" if testimonio.activo else "desactivado"} exitosamente'
            })
        except Exception as e:
            print(f"Error toggle_activo: {str(e)}")
            return Response(
                {'error': 'Error al cambiar estado del testimonio'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    def create(self, request, *args, **kwargs):
        """Crear testimonio con manejo de imagen"""
        print("=== CREAR TESTIMONIO ===")
        print("Request data:", request.data)
        
        try:
            # Función helper para extraer valores
            def get_value(data, key, default=None):
                value = data.get(key, default)
                if isinstance(value, list) and len(value) > 0:
                    return value[0]
                return value if value != '' else default
            
            data = {}
            data['nombre'] = get_value(request.data, 'nombre', '')
            data['cargo'] = get_value(request.data, 'cargo', '')
            data['empresa'] = get_value(request.data, 'empresa', '')
            data['texto'] = get_value(request.data, 'texto', '')
            
            # Rating
            rating_value = get_value(request.data, 'rating', '5')
            data['rating'] = int(rating_value) if rating_value else 5
            
            # Orden
            orden_value = get_value(request.data, 'orden', '0')
            data['orden'] = int(orden_value) if orden_value else 0
            
            # Activo
            activo_value = get_value(request.data, 'activo', 'true')
            data['activo'] = activo_value.lower() in ['true', '1', 'yes'] if isinstance(activo_value, str) else bool(activo_value)
            
            # Asignar trabajador que lo crea
            if request.user.is_authenticated:
                try:
                    trabajador = Trabajador.objects.get(user=request.user)
                    data['creado_por'] = trabajador.id
                except Trabajador.DoesNotExist:
                    pass
            
            print(f"Datos procesados: {data}")
            
            # Validar campos obligatorios
            if not data.get('nombre'):
                return Response(
                    {'error': 'El nombre es obligatorio'}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            if not data.get('empresa'):
                return Response(
                    {'error': 'La empresa es obligatoria'}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            if not data.get('texto'):
                return Response(
                    {'error': 'El texto del testimonio es obligatorio'}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Manejar imagen si existe
            if 'foto_local' in request.FILES:
                imagen_file = request.FILES['foto_local']
                if isinstance(imagen_file, list):
                    imagen_file = imagen_file[0]
                
                print(f"Subiendo foto: {imagen_file.name}")
                
                try:
                    imgbb_url = upload_to_imgbb(imagen_file)
                    if imgbb_url:
                        data['foto'] = imgbb_url
                        print(f"✅ Foto subida: {imgbb_url}")
                except Exception as img_error:
                    print(f"❌ Error al subir foto: {str(img_error)}")
            
            # Crear el serializer
            serializer = self.get_serializer(data=data)
            
            if not serializer.is_valid():
                print("❌ ERRORES DE VALIDACIÓN:")
                print(serializer.errors)
                return Response(
                    {'error': 'Datos inválidos', 'details': serializer.errors}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Guardar el testimonio
            testimonio = serializer.save()
            print(f"✅ Testimonio creado: ID {testimonio.id}")
            
            return Response(serializer.data, status=status.HTTP_201_CREATED)
            
        except Exception as e:
            print(f"❌ Error inesperado: {str(e)}")
            import traceback
            traceback.print_exc()
            return Response(
                {'error': f'Error interno del servidor: {str(e)}'}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    def update(self, request, *args, **kwargs):
        """Actualizar testimonio"""
        print("=== ACTUALIZAR TESTIMONIO ===")
        
        instance = self.get_object()
        
        try:
            # Función helper para extraer valores
            def get_value(data, key, default=None):
                value = data.get(key, default)
                if isinstance(value, list) and len(value) > 0:
                    return value[0]
                return value if value != '' else default
            
            data = {}
            data['nombre'] = get_value(request.data, 'nombre', instance.nombre)
            data['cargo'] = get_value(request.data, 'cargo', instance.cargo)
            data['empresa'] = get_value(request.data, 'empresa', instance.empresa)
            data['texto'] = get_value(request.data, 'texto', instance.texto)
            
            # Rating
            rating_value = get_value(request.data, 'rating', instance.rating)
            data['rating'] = int(rating_value) if rating_value else instance.rating
            
            # Orden
            orden_value = get_value(request.data, 'orden', instance.orden)
            data['orden'] = int(orden_value) if orden_value else instance.orden
            
            # Activo
            activo_value = get_value(request.data, 'activo', instance.activo)
            data['activo'] = activo_value.lower() in ['true', '1', 'yes'] if isinstance(activo_value, str) else bool(activo_value)
            
            # Manejar imagen si existe
            if 'foto_local' in request.FILES:
                imagen_file = request.FILES['foto_local']
                if isinstance(imagen_file, list):
                    imagen_file = imagen_file[0]
                
                try:
                    imgbb_url = upload_to_imgbb(imagen_file)
                    if imgbb_url:
                        data['foto'] = imgbb_url
                        print(f"✅ Foto actualizada: {imgbb_url}")
                except Exception as img_error:
                    print(f"❌ Error al subir foto: {str(img_error)}")
            elif instance.foto:
                data['foto'] = instance.foto
            
            # Actualizar con el serializer
            serializer = self.get_serializer(instance, data=data, partial=False)
            
            if not serializer.is_valid():
                print("❌ ERRORES DE VALIDACIÓN:")
                print(serializer.errors)
                return Response(
                    {'error': 'Datos inválidos', 'details': serializer.errors}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            serializer.save()
            print(f"✅ Testimonio actualizado: ID {instance.id}")
            
            return Response(serializer.data)
            
        except Exception as e:
            print(f"❌ Error inesperado: {str(e)}")
            import traceback
            traceback.print_exc()
            return Response(
                {'error': f'Error interno del servidor: {str(e)}'}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )




class ContactoViewSet(viewsets.ModelViewSet):
    """
    ViewSet para gestionar mensajes de contacto
    """
    queryset = Contacto.objects.all()
    serializer_class = ContactoSerializer
    
    def get_permissions(self):
        """
        Permisos personalizados:
        - Cualquiera puede crear (POST)
        - Solo staff puede ver la lista y detalles (GET, PUT, DELETE)
        """
        if self.action == 'create':
            return [AllowAny()]
        return [IsAuthenticated(), permissions.IsAdminUser()]
    
    def create(self, request, *args, **kwargs):
        """
        Crear un nuevo mensaje de contacto
        """
        print("=== CREAR MENSAJE DE CONTACTO ===")
        print("Datos recibidos:", request.data)
        
        serializer = self.get_serializer(data=request.data)
        
        if not serializer.is_valid():
            print("❌ Errores de validación:", serializer.errors)
            return Response(
                {'error': 'Datos inválidos', 'details': serializer.errors},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        try:
            contacto = serializer.save()
            print(f"✅ Mensaje de contacto creado: ID {contacto.id}")
            
            return Response(
                {
                    'success': True,
                    'message': 'Mensaje enviado exitosamente. Te contactaremos pronto.',
                    'data': serializer.data
                },
                status=status.HTTP_201_CREATED
            )
        
        except Exception as e:
            print(f"❌ Error al crear mensaje: {str(e)}")
            return Response(
                {'error': f'Error al enviar mensaje: {str(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
