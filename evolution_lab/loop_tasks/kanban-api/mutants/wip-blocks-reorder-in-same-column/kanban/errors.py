class ApiError(Exception):
    def __init__(self, status, code, headers=None, **extra):
        super().__init__(code)
        self.status, self.code, self.headers, self.extra = status, code, headers or {}, extra

    def payload(self):
        return {'error': {'code': self.code, 'message': self.code.replace('_', ' '), **self.extra}}
