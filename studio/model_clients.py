"""Select the provider's native protocol while retaining one shared profile/credential."""
from urllib.parse import urlsplit
from .model import Model
from .cloud_research import ResearchModel
from .anthropic_research import AnthropicResearchModel

def model_client(config,key_loader=None,*,research=False):
    if config.get('web_search')=='anthropic' or urlsplit(config.get('base_url','')).hostname=='api.anthropic.com':
        return AnthropicResearchModel(config,key_loader=key_loader)
    if research and config.get('web_search')=='responses':
        return ResearchModel(config,key_loader=key_loader)
    return Model(config,key_loader=key_loader)

def research_client(config,key_loader=None):
    return model_client(config,key_loader=key_loader,research=True)
