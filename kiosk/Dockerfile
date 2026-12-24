FROM alpine:3.21
RUN apk add --no-cache xorg-server xf86-input-libinput libinput-libs eudev-libs xinit chromium mesa-dri-gallium font-dejavu font-noto curl
COPY start.sh /start.sh
COPY xorg.conf /etc/X11/xorg.conf
CMD ["/bin/sh","/start.sh"]
