from rest_framework.renderers import JSONRenderer


class EnvelopeJSONRenderer(JSONRenderer):
    def render(self, data, accepted_media_type=None, renderer_context=None):
        response = renderer_context.get("response") if renderer_context else None
        if response is not None and response.status_code >= 400:
            if isinstance(data, dict) and "success" in data:
                return super().render(data, accepted_media_type, renderer_context)
        if isinstance(data, dict) and "success" in data and ("data" in data or "error" in data):
            return super().render(data, accepted_media_type, renderer_context)
        if response is not None and response.status_code == 204:
            return b""
        return super().render({"success": True, "data": data}, accepted_media_type, renderer_context)
