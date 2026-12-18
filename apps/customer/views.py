"""The customer's menu (DOC-0009, Appendix B.2), for now a static mock-up: a placeholder until Orders is built
(CONVENTIONS 162). A guest opens it from the code in their room, so it needs no sign-in."""
from django.views.generic import TemplateView


class MenuView(TemplateView):
    template_name = 'customer/menu.html'
