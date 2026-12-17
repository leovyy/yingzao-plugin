"""Shared project reservations around the existing API transport, no retries."""
import uuid
from errors import ProviderError
from production_budget import ProjectBudget, BudgetExceeded


class BudgetedApiExecutor:
    backend='configured_api'
    supports_background_parameter=True
    def __init__(self,provider,store,pid):
        self.provider=provider;self.config=provider.config
        self.budget=ProjectBudget(store,pid)
    def __getattr__(self,name):return getattr(self.provider,name)
    def _request(self,kind,callback):
        call_id='api-'+uuid.uuid4().hex
        value=self.config.get('image_reserve' if kind=='image' else 'text_reserve')
        local_image=kind=='image' and self.config.get('open_source_image_backend')=='sdcpp'
        estimate=0.0 if local_image else value if value and value>0 else None
        try:reservation=self.budget.reserve(call_id,kind,estimate)
        except BudgetExceeded as exc:
            raise ProviderError(str(exc),code='project_budget',stage=kind,outcome='not_sent') from None
        if not reservation['dispatch_allowed']:
            raise ProviderError('调用已有预留，须先核对原结果，不能重复提交。',code='duplicate_dispatch',outcome='not_sent')
        try:
            result=callback()
        except Exception as exc:
            self.budget.fail(call_id,getattr(exc,'outcome','unknown'))
            raise
        usage=result.get('usage',{}) if isinstance(result,dict) else result[1] if isinstance(result,tuple) and len(result)>1 else {}
        self.budget.finish(call_id,usage=usage,actual=0.0 if local_image else None)
        return result
    def call(self,path,payload):
        return self._request('image' if path.startswith('images/') else 'text',lambda:self.provider.call(path,payload))
    def expand(self,prompt,search_query=None):
        # Use the established implementation, but its self.call traverses this
        # adapter exactly once. No nested reservation around an expand call.
        return type(self.provider).expand(self,prompt,search_query)
    def image(self,prompt,size,*,on_partial=None,background=None):
        # The existing image method may stream using a different transport.
        # Reserve once around that method, rather than also wrapping its call.
        options=dict(on_partial=on_partial)
        if background is not None:options['background']=background
        return self._request('image',lambda:self.provider.image(prompt,size,**options))
    def image_with_roles(self,prompt,size,images,roles):
        method=getattr(self.provider,'image_with_roles',None)
        if method:return self._request('image',lambda:method(prompt,size,images,roles))
        from provider_extras import edit_image
        return self._request('image',lambda:edit_image(self.provider,prompt,size,images[0],reference_images=images[1:]))
    def execute_image_edit(self,prompt,size,image_bytes,reference_images=None,*,on_partial=None,background=None):
        from provider_extras import edit_image
        return self._request('image',lambda:edit_image(self.provider,prompt,size,image_bytes,
            reference_images=reference_images,on_partial=on_partial,background=background))
