"""Robot models API (rooted at /api/robot/). Readable by everyone signed in; changed with site.robot_models;
every change audited. Robot models are never deleted (robots and plans will refer to them)."""
from django.db import transaction
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core import audit
from apps.core.permissions import HasCapability

from .models import RobotModel
from .serializers import RobotModelSerializer

PERMS = [IsAuthenticated, HasCapability('site', 'robot_models')]


class RobotModelListView(APIView):
    permission_classes = PERMS

    def get(self, request):
        return Response(RobotModelSerializer(RobotModel.objects.all(), many=True).data)

    def post(self, request):
        serializer = RobotModelSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            model = serializer.save(created_by=request.user)
            audit.record(request.user, 'create', model, None, audit.snapshot(model))
        return Response(RobotModelSerializer(model).data, status=status.HTTP_201_CREATED)


class RobotModelDetailView(APIView):
    permission_classes = PERMS

    def get(self, request, pk):
        model = RobotModel.objects.filter(pk=pk).first()
        if model is None:
            return Response(status=status.HTTP_404_NOT_FOUND)
        return Response(RobotModelSerializer(model).data)

    def patch(self, request, pk):
        model = RobotModel.objects.filter(pk=pk).first()
        if model is None:
            return Response(status=status.HTTP_404_NOT_FOUND)
        serializer = RobotModelSerializer(model, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            before = audit.snapshot(model)
            model = serializer.save()
            audit.record_update(request.user, model, before, audit.snapshot(model))
        return Response(RobotModelSerializer(model).data)
