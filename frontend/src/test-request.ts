/**
 * jsdom ships its own `FormData`/`File`, which Node's `Request` cannot serialise: depending on the Node version the
 * body turns into the text "[object FormData]" or the request hangs. Tests never send the request anywhere, so keep
 * the form as it is and hand it back from `formData()`. Real browsers are not affected.
 */
const NativeRequest = globalThis.Request
const forms = new WeakMap<Request, FormData>()

class TestRequest extends NativeRequest {
  constructor(input: RequestInfo | URL, init?: RequestInit) {
    const form = init?.body instanceof FormData ? init.body : null
    if (form) {
      const headers = new Headers(init?.headers)
      headers.set('content-type', 'multipart/form-data; boundary=test')
      super(input, { ...init, body: null, headers })
      forms.set(this, form)
    } else {
      super(input, init)
    }
  }

  override clone(): Request {
    const copy = super.clone()
    const form = forms.get(this)
    if (form) {
      Object.setPrototypeOf(copy, TestRequest.prototype)
      forms.set(copy, form)
    }
    return copy
  }

  override async formData(): Promise<FormData> {
    return forms.get(this) ?? super.formData()
  }
}

globalThis.Request = TestRequest as unknown as typeof Request
