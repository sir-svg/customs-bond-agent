"""Single online analysis job; polling avoids keeping an HTTP request open for OCR."""
from threading import Lock, Thread, Timer

from cloud_access import ACCESS
from local_upload import UploadError


class CloudJobs:
    def __init__(self):
        self.guard=Lock();self.job=None

    def start(self,session,action,work_lock):
        if not work_lock.acquire(blocking=False):return False
        with self.guard:self.job={'session':session,'status':'running'}
        def run():
            try:
                info,files=action()
                if not ACCESS.put(session,files):raise UploadError('会话已过期，请重新登录。')
                info.update({'download_base':'/test-result/','downloads':list(files)})
                outcome={'status':'done','result':info}
            except UploadError as exc:outcome={'status':'failed','error':str(exc)}
            except Exception:outcome={'status':'failed','error':'服务器分析失败，请检查文件与商业 OCR 配置。'}
            finally:
                with self.guard:
                    if self.job and self.job['session']==session:
                        self.job.update(outcome)
                        finished=self.job
                        def expire():
                            with self.guard:
                                if self.job is finished:self.job=None
                        timer=Timer(20*60,expire);timer.daemon=True;timer.start()
                work_lock.release()
        Thread(target=run,daemon=True).start()
        return True

    def get(self,session):
        with self.guard:
            if not self.job or self.job['session']!=session:return None
            return {k:v for k,v in self.job.items() if k!='session'}

    def clear(self,session):
        with self.guard:
            if self.job and self.job['session']==session:self.job=None


JOBS=CloudJobs()
