"""API views for persistent instructor raster review drafts and approval."""

from functools import wraps

from django.http import Http404
from rest_framework.decorators import api_view
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from . import raster_review


def _require_staff(request):
    if not request.user.is_staff:
        raise PermissionDenied()
    return request.user


def raster_checked(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        try:
            return view(request, *args, **kwargs)
        except raster_review.DraftConflict as ex:
            return Response(raster_review.conflict_payload(ex.draft), status=409)
        except raster_review.DraftStateError as ex:
            return Response({"detail": str(ex)[:300], "state_error": True}, status=409)
        except PermissionError as ex:
            raise PermissionDenied(str(ex)[:200]) from ex
        except Http404:
            raise
        except ValueError as ex:
            return Response({"detail": str(ex)[:300]}, status=400)
        except (KeyError, TypeError, AttributeError, IndexError, OverflowError, OSError):
            return Response(
                {"detail": "Check the raster draft payload and field names."}, status=400
            )

    return wrapped


def _owned_or_404(user, pk):
    draft = raster_review.get_owned_draft(user, pk)
    if not draft:
        return None
    return draft


def _not_found():
    return Response({"detail": "This raster draft was not found."}, status=404)


@api_view(["GET", "POST"])
@raster_checked
def drafts(request):
    user = _require_staff(request)
    if request.method == "GET":
        params = request.query_params
        return Response(raster_review.list_drafts(user, params))
    draft, created = raster_review.register_draft(user, request.data)
    return Response(
        {"draft": raster_review.draft_detail(draft), "created": created},
        status=201 if created else 200,
    )


@api_view(["GET"])
@raster_checked
def draft_detail_view(request, pk):
    user = _require_staff(request)
    draft = _owned_or_404(user, pk)
    if not draft:
        return _not_found()
    return Response({"draft": raster_review.draft_detail(draft)})


@api_view(["POST"])
@raster_checked
def draft_save(request, pk):
    user = _require_staff(request)
    result = raster_review.save_draft(user, pk, request.data)
    if result is None:
        return _not_found()
    return Response(result)


@api_view(["POST"])
@raster_checked
def draft_validate(request, pk):
    user = _require_staff(request)
    detail = raster_review.validate_draft(user, pk, request.data)
    if detail is None:
        return _not_found()
    return Response(
        {
            "draft": detail,
            "validation": detail.get("validation") or {},
            "status": detail.get("status"),
        }
    )


@api_view(["POST"])
@raster_checked
def draft_approve(request, pk):
    user = _require_staff(request)
    result = raster_review.approve_draft(user, pk, request.data)
    if result is None:
        return _not_found()
    return Response(result)


@api_view(["POST"])
@raster_checked
def draft_revert(request, pk):
    user = _require_staff(request)
    result = raster_review.revert_draft(user, pk, request.data)
    if result is None:
        return _not_found()
    return Response(result)


@api_view(["GET"])
@raster_checked
def draft_revisions(request, pk):
    user = _require_staff(request)
    result = raster_review.list_revisions(user, pk)
    if result is None:
        return _not_found()
    return Response(result)


@api_view(["GET"])
@raster_checked
def draft_revision_detail(request, pk, number):
    user = _require_staff(request)
    result = raster_review.get_revision(user, pk, number)
    if result is None:
        return _not_found()
    return Response(result)


@api_view(["GET"])
@raster_checked
def draft_diff(request, pk):
    user = _require_staff(request)
    result = raster_review.get_diff(user, pk, request.query_params)
    if result is None:
        return _not_found()
    return Response(result)


@api_view(["GET"])
@raster_checked
def draft_review_payload(request, pk):
    user = _require_staff(request)
    payload = raster_review.get_review_payload(user, pk)
    if payload is None:
        return _not_found()
    return Response(
        {
            "review_payload": payload,
            "assignment_payload": payload.get("assignment_payload") or {},
        }
    )


@api_view(["POST"])
@raster_checked
def fingerprint(request):
    _require_staff(request)
    uploaded = request.FILES.get("file")
    if not uploaded:
        raise ValueError("Select a PDF file to fingerprint.")
    if uploaded.size > 12 * 1024 * 1024:
        raise ValueError("Select a file of 12 MB or less.")
    raw = uploaded.read()
    if not raw.startswith(b"%PDF"):
        raise ValueError("Select a PDF file to fingerprint.")
    return Response(
        {
            "fingerprint": raster_review.fingerprint_bytes(raw),
            "name": uploaded.name[:255],
            "size": uploaded.size,
        }
    )
