"""Machine-to-machine endpoint for policy check results."""
import logging

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import DatabaseError
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from rest_framework import status
from rest_framework.parsers import JSONParser
from rest_framework.response import Response
from rest_framework.views import APIView

from .permissions import HasPolicyUpdateToken
from .serializers import PolicyCheckRunInputSerializer
from .services.ingestion import RunConflictError, ingest_policy_check

logger = logging.getLogger(__name__)


@method_decorator(never_cache, name='dispatch')
class PolicyUpdateIngestView(APIView):
    authentication_classes = []
    permission_classes = [HasPolicyUpdateToken]
    parser_classes = [JSONParser]
    http_method_names = ['post', 'options']

    def post(self, request):
        serializer = PolicyCheckRunInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            result = ingest_policy_check(serializer.validated_data)
        except RunConflictError:
            return Response({'detail': '동일 실행 ID에 다른 데이터가 전달되었습니다.'}, status=status.HTTP_409_CONFLICT)
        except DjangoValidationError:
            return Response({'detail': '정책 변경 데이터가 저장 제약조건을 충족하지 않습니다.'}, status=status.HTTP_400_BAD_REQUEST)
        except DatabaseError:
            # Do not log request bodies, tokens, or database exception contents.
            logger.error('Policy update ingestion failed due to a database error.')
            return Response({'detail': '정책 변경 내역 저장에 실패했습니다.'}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        return Response(result, status=status.HTTP_200_OK if result['replayed'] else status.HTTP_201_CREATED)
