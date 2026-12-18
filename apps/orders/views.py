"""The kitchen screen (DOC-0009, Appendix B.2), for now a static mock-up with made-up tickets: a placeholder
until Orders is built (CONVENTIONS 162). It shows no real data, so it needs no sign-in yet; the built screen will."""
from django.views.generic import TemplateView


class KitchenView(TemplateView):
    template_name = 'orders/kitchen.html'
