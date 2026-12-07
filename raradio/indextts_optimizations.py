"""Instance-scoped inference optimizations for the pinned IndexTTS engine.

Convolution adapters follow mlx-indextts (MIT, Copyright 2026 Didi).
See LICENSE-INDEXTTS for the retained upstream notice.

Import only after the runtime check, on a machine with Metal access. The model
must have loaded its final weights before optimize(); compiled weights are fixed.
"""


def device_pad1d(x, left, right):
    import mlx.core as mx
    if left == right == 0:
        return x
    length = x.shape[1]
    if length == 1:
        return mx.repeat(x, 1 + left + right, axis=1)
    if length < 1:
        raise ValueError('Cannot reflect-pad an empty sequence')
    period = 2 * (length - 1)
    indices = mx.arange(-left, length + right) % period
    return mx.take(x, mx.where(indices < length, indices, period - indices), axis=1)


def wrap_convolution(original):
    import mlx.nn as nn

    class DeviceConvolution(nn.Module):
        def __init__(self):
            super().__init__()
            self.original = original

        def __call__(self, x):
            if self.original._dilation != 1:
                return self.original(x)
            padding = self.original.kernel_size - 1
            x = device_pad1d(x.transpose(0, 2, 1), padding // 2, padding - padding // 2)
            return self.original.conv(x).transpose(0, 2, 1)

    return DeviceConvolution()


def optimize(model):
    import mlx.core as mx
    estimator = model.s2mel_mlx.cfm.estimator
    if estimator.final_layer_type != 'wavenet':
        raise ValueError('The optimized IndexTTS adapter requires the WaveNet final layer')
    estimator.wavenet.in_layers = [wrap_convolution(conv) for conv in estimator.wavenet.in_layers]
    mx.eval(estimator.parameters())
    model.s2mel_mlx.cfm.estimator = mx.compile(lambda *args: estimator(*args))
